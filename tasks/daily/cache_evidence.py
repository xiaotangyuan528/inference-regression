"""Collect request-scoped evidence in an exclusive Linux Docker run."""
from collections import Counter
import ctypes
import hashlib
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


class Incomplete(ValueError):
    """The probe or its replay cannot establish the expected evidence."""


def require_written_objects(written, available):
    """A read may access a subset, but it must start with the whole cold write intact."""
    if not written or not written.issubset(available):
        raise Incomplete("Cold write objects missing before readback")


def counters(raw, extra=()):
    result = {}
    accepted = (*WRITE, *READ, *ERRORS, *METRICS, *extra)
    for line in raw.splitlines():
        match = re.fullmatch(r"([\w:]+)(\{.*\})?\s+(\S+)(?:\s+\d+)?", line)
        if match and match[1] in accepted:
            key = match[1] + (match[2] or "")
            if key in result:
                raise Incomplete(f"Duplicate metric for {match[1]}")
            value = float(match[3])
            if not 0 <= value < float("inf"):
                raise Incomplete(f"Invalid metric for {match[1]}")
            result[key] = value
    return result


def difference(before, after):
    if any(key not in after or after[key] < value for key, value in before.items()):
        raise Incomplete("Counter disappeared or reset during the request")
    deltas = {}
    for key, value in after.items():
        name = key.split("{", 1)[0]
        deltas[name] = deltas.get(name, 0) + value - before.get(key, 0)
    return deltas


def evaluate_minimums(minimums, deltas, checks, missing, mapping=None):
    for name, minimum in minimums.items():
        counter = (mapping or {}).get(name, name)
        if counter not in deltas:
            missing.append(name)
        else:
            checks["minimum:" + name] = deltas[counter] >= minimum


def tracked_metrics(profile, phase):
    mapping = contract(profile).metrics(phase)
    minimums = profile.get("minimum_deltas", {}).get(phase, {})
    tracked = set(mapping.values()) | {mapping.get(k, k) for k in minimums}
    return mapping, minimums, tracked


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


def complete_direct_load(events, tp_size=1):
    if type(tp_size) is not int or tp_size < 1:
        return False
    workers = {}
    for event in events:
        match = re.fullmatch(r"direct-load:(\d+):(\d+):(\d+)", event)
        if match:
            rank, count, layer = map(int, match.groups())
            if count < 2 or layer >= count or rank >= tp_size:
                return False
            workers.setdefault((rank, count), set()).add(layer)
    return (len(workers) == tp_size and len({count for _, count in workers}) == 1
            and all(len(layers) == count for (_, count), layers in workers.items()))


def log_offsets(output, engine):
    logs = [output / (engine + ".log"), *sorted((output / (engine + "-ucm")).rglob("*.log*"))]
    return {f.relative_to(output).as_posix(): f.stat().st_size for f in logs if f.is_file()}


def log_window(output, engine, start, end=None):
    """Keep connector identity from startup but attribute errors to just this request window."""
    files = log_offsets(output, engine)
    stop = files if end is None else end
    if not set(start) <= set(stop) <= set(files) or engine + ".log" not in stop:
        raise Incomplete("Engine log removed or rotated")
    current, opened, hashes = [], [], {}
    for key, high in stop.items():
        low = start.get(key, 0)
        if type(low) is not int or type(high) is not int or not 0 <= low <= high <= files[key]:
            raise Incomplete("Invalid engine log interval")
        with (output / key).open("rb") as stream:
            raw = stream.read(high)
        if len(raw) != high:
            raise Incomplete("Engine log truncated")
        hashes[key] = hashlib.sha256(raw).hexdigest()
        opened.append(raw.decode("utf-8", errors="replace"))
        current.append(raw[low:].decode("utf-8", errors="replace"))
    return "\n".join(opened), "\n".join(current), dict(start=start, end=stop, sha256=hashes)


def check_window(output, engine, span):
    opened, current, expected = log_window(output, engine, span["start"], span["end"])
    if expected != span or not clean({}, current):
        raise Incomplete("Engine errors or changed log window")
    if not LAYERWISE_CONNECTOR.search(opened) or not fake_configured(opened, output / "cache"):
        raise Incomplete("Missing layerwise ASU FAKE connector or wrong cache path")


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
        if write and "direct-save" not in events:
            return "SGLang Direct Linker offload completion"
        if not write and not complete_direct_load(events, case.get("tensor_parallel_size")):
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
