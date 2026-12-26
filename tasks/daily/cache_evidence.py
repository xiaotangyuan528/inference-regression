"""Collect request-scoped evidence in an exclusive Linux Docker run."""
from collections import Counter
import ctypes
import json
import os
import re
import struct

from connector_adapters import EXTERNAL, PREFETCH, READ, WRITE, contract

ERRORS = (
    "ucm:connector_dump_submit_errors_total",
    "ucm:connector_dump_wait_errors_total",
    "ucm:connector_lookup_errors_total",
    "ucm:connector_load_submit_errors_total",
    "ucm:connector_load_wait_errors_total",
    "ucm:connector_load_invalid_requests_total",
)
NATIVE_ERROR = re.compile(r"ASU .* failed:|Failed to (?:init|shutdown) ASU client:", re.I)
LAYERWISE_CONNECTOR = re.compile(
    r"Init UCM(?:HybridLinearAttention)?LayerWiseConnector\b|"
    r"\bUCMHybridLinearAttentionLayerWiseConnector initialized\b"
)



METRICS = (EXTERNAL, PREFETCH)
MC_ERROR = re.compile(r"KVClient (?:load|store|entry).*fail|failed to register buffer|"
                      r"Mooncake (?:prefetch load batch|offload) failed", re.I)
PREFETCH_ERRORS = ("prefetch-save-error", "prefetch-load-error")


class FileReads:
    """Record the first read of each cold-write object during this request.

    The proof is a set, not an access count. With IN_ONESHOT each watched file
    queues at most its first IN_ACCESS and the kernel's IN_IGNORED notification.
    This bounds traffic even when many layers and ranks reread the same files.
    """
    IN_ACCESS = 0x00000001
    IN_Q_OVERFLOW = 0x00004000
    IN_ONESHOT = 0x80000000

    def __init__(self, cache, keys):
        self.names = {}
        self.fd = None
        if not keys:
            return
        libc = ctypes.CDLL(None, use_errno=True)
        libc.inotify_add_watch.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32)
        self.fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(), "inotify_init1")
        try:
            for name in keys:
                wd = libc.inotify_add_watch(
                    self.fd, os.fsencode(cache / name), self.IN_ACCESS | self.IN_ONESHOT
                )
                if wd < 0:
                    raise OSError(ctypes.get_errno(), "Cannot watch " + name)
                self.names[wd] = name
        except BaseException:
            self.close()
            raise

    def collect(self):
        seen = set()
        while self.fd is not None:
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                break
            offset = 0
            while offset < len(data):
                wd, mask, _, size = struct.unpack_from("iIII", data, offset)
                offset += 16 + size
                if mask & self.IN_Q_OVERFLOW:
                    raise OSError("FAKE read event queue overflow")
                if mask & self.IN_ACCESS:
                    seen.add(self.names[wd])
        return sorted(seen)

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def complete_direct_load(events, tp_size=1, expected_layers=None, attn_dp_size=1):
    """Require a full load on every local TP rank of each participating replica."""
    if (type(tp_size) is not int or tp_size < 1 or type(attn_dp_size) is not int
            or attn_dp_size < 1 or tp_size % attn_dp_size):
        return False
    local_tp = tp_size // attn_dp_size
    workers = {}
    for event in events:
        if not event.startswith("direct-load"):
            continue
        match = re.fullmatch(r"direct-load:(\d+):(\d+):(\d+)(?::dp(\d+):tp(\d+))?", event)
        if not match or (attn_dp_size > 1 and match[4] is None):
            return False
        rank, count, layer = map(int, match.groups()[:3])
        replica = int(match[4] or 0)
        if (replica >= attn_dp_size or (match[5] is not None and int(match[5]) != local_tp)
                or count < 2 or layer >= count or rank >= local_tp
                or (expected_layers is not None and count != expected_layers)):
            return False
        workers.setdefault((replica, rank, count), set()).add(layer)
    replicas = {dp for dp, _, _ in workers}
    return (len(workers) == local_tp * len(replicas) and len({n for _, _, n in workers}) == 1
            and all(len(layers) == n for (_, _, n), layers in workers.items()))


def clean(deltas, logs):
    return not (MC_ERROR.search(logs) or NATIVE_ERROR.search(logs)
                or any(deltas.get(name, 0) for name in ERRORS))


def fake_configured(logs, cache):
    return (re.search(r"AsuStore::TransProviderBackend to fake\b", logs, re.I)
            and f"AsuStore::FakeBackendPath to {cache}." in logs)


def native(phase, deltas, logs, objects, cache, proof=None):
    proof = proof or contract(dict(engine="vllm_ascend", connector="ucm", layerwise=True))
    mapping = proof.metrics(phase)
    names = mapping.values()
    checks = {"no_cache_errors": clean(deltas, logs)}
    missing = [name for name in names if name not in deltas]
    if not LAYERWISE_CONNECTOR.search(logs) or not fake_configured(logs, cache):
        missing.append("layerwise connector and native ASU FAKE backend logs")
    checks.update({signal: deltas.get(name, 0) > 0 for signal, name in mapping.items()})
    if phase == "write":
        checks["kvclient_write_observed"] &= bool(objects)
    return checks, missing


def range_events(raw):
    """Normalize only the current request's vLLM-Ascend range and commit records."""
    events = []
    saves = Counter()
    for line in raw.splitlines():
        _, marker, body = line.partition("[KVPOOL_RANGE_DEBUG]")
        if not marker:
            continue
        try:
            row, _ = json.JSONDecoder().raw_decode(body.lstrip())
            if row["event"] not in ("range", "commit"):
                continue
            layer, count, results = row["layer_id"], row["key_count"], row["results"]
            if (type(layer) is not int or layer < 0 or type(count) is not int or count < 1
                    or not isinstance(results, list) or len(results) != count
                    or any(type(value) is not int for value in results)):
                raise ValueError("Invalid range result")
            if row["event"] == "commit":
                # AscendStore emits the final group's successful range immediately
                # before the commit. Workers may interleave their log lines.
                if any(results) or not saves[layer, count]:
                    events.append("range-error")
                else:
                    saves[layer, count] -= 1
                    events.append("range-commit")
            else:
                direction, sizes = row["direction"], row["requested_bytes"]
                if (direction not in ("save", "load") or not isinstance(sizes, list) or len(sizes) != count
                        or any(type(size) is not int or size <= 0 for size in sizes)):
                    raise ValueError("Invalid range size")
                events.append(f"range-{direction}:{layer}" if results == sizes else "range-error")
                if direction == "save" and results == sizes:
                    saves[layer, count] += 1
        except (TypeError, KeyError, ValueError):
            events.append("range-unreadable")
    return events


def callback_error(case, phase, events):
    """Reject the same missing completion at request time and when replaying archived IO."""
    collector = contract(case).collector
    write = phase == "write"
    if not isinstance(events, list) or any(not isinstance(x, str) for x in events):
        return "Invalid callback list"
    if collector == "ranges":
        direction = "save" if write else "load"
        layers = {event for event in events if re.fullmatch(rf"range-{direction}:[0-9]+", event)}
        if ("range-error" in events or "range-unreadable" in events or len(layers) < 2
                or (write and "range-commit" not in events)):
            return "Incomplete Mooncake per-layer transfers or commit"
    elif collector in ("layer", "block", "direct_prefetch"):
        if collector == "direct_prefetch" and any(x in events for x in PREFETCH_ERRORS):
            return "Mooncake transfer did not complete successfully"
        prefix = "prefetch" if collector == "direct_prefetch" else collector
        event = prefix + ("-save" if write else "-load")
        if event not in events:
            return event
    elif collector == "direct":
        if "direct-io-error" in events:
            return "SGLang Direct Linker IO failed"
        if write and "direct-save" not in events:
            return "SGLang Direct Linker offload completion"
        layers = case.get("checkpoint", {}).get("num_hidden_layers") if case.get("weight_format") else None
        replicas = case.get("engine_options", {}).get("attn_dp_size", 1)
        if not write and not complete_direct_load(events, case["tensor_parallel_size"], layers, replicas):
            return "SGLang per-layer load evidence unavailable"
    return None


def assess(case, phase, deltas, logs, events, objects, cache):
    write = phase == "write"
    try:
        proof = contract(case)
    except (ValueError, KeyError) as exc:
        return {"no_cache_errors": clean(deltas, logs), "connector_evidence": False}, [str(exc)]
    if proof.collector == "native_layers":
        checks, missing = native(phase, deltas, logs, objects, cache, proof)
        if not write:
            checks["written_objects_read"] = bool(objects)
        return checks, missing
    checks = {"no_cache_errors": clean(deltas, logs),
              "new_fake_objects" if write else "written_objects_read": bool(objects)}
    missing = []
    if proof.backend == "plugin":
        plugin = cache.parent / "runtime/plugin/lib/libkvclient_mooncake_plugin.so"
        if not re.search(r"Initialized external store:\s+" + re.escape(str(plugin)) + r"(?=\s|$)", logs):
            missing.append("KV Client Mooncake plugin initialization")
    elif not fake_configured(logs, cache):
        missing.append("ASU Store FAKE path")
    required = proof.metrics(phase)
    if proof.collector in ("layer", "block", "direct", "direct_prefetch", "ranges"):
        problem = callback_error(case, phase, events)
        if problem:
            missing.append(problem)
        if proof.collector == "ranges" and isinstance(events, list) and "range-error" in events:
            checks["no_cache_errors"] = False
        if proof.collector == "direct" and isinstance(events, list) and "direct-io-error" in events:
            checks["no_cache_errors"] = False
        if proof.collector == "direct_prefetch":
            if isinstance(events, list) and any(x in events for x in PREFETCH_ERRORS):
                checks["no_cache_errors"] = False
            if not write:
                checks["external_prefetch_observed"] = not problem
    elif proof.collector == "hicache":
        if not re.search(r"hicache_mem_layout\s*[=:]\s*['\"]?page_first\b", logs):
            missing.append("HiCache page_first runtime layout")
    else:
        missing.append("Unsupported evidence collector")
    for signal, name in required.items():
        if name not in deltas:
            missing.append(name)
        else:
            checks[signal] = deltas[name] > 0
    checks["connector_evidence"] = not missing
    return checks, missing
