"""Collect request-scoped evidence in an exclusive Linux Docker run."""
import ctypes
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
MC_ERROR = re.compile(r"KVClient (?:load|store|entry).*fail|failed to register buffer", re.I)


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


def clean(deltas, logs):
    return not (MC_ERROR.search(logs) or NATIVE_ERROR.search(logs)
                or any(deltas.get(name, 0) for name in ERRORS))


def fake_configured(logs, cache):
    return (re.search(r"AsuStore::TransProviderBackend to fake\b", logs, re.I)
            and f"AsuStore::FakeBackendPath to {cache}." in logs)


def native(phase, deltas, logs, objects, cache):
    names = WRITE if phase == "write" else READ
    checks = {"no_cache_errors": clean(deltas, logs)}
    missing = [name for name in names if name not in deltas]
    if not LAYERWISE_CONNECTOR.search(logs) or not fake_configured(logs, cache):
        missing.append("layerwise connector and native ASU FAKE backend logs")
    if phase == "write":
        checks.update(kvclient_write_observed=deltas.get(WRITE[0], 0) > 0 and bool(objects),
                      layerwise_write_observed=deltas.get(WRITE[1], 0) > 0)
    else:
        checks.update(external_hit=deltas.get(READ[0], 0) > 0,
                      kvclient_load_observed=deltas.get(READ[1], 0) > 0,
                      layerwise_wait_completed=deltas.get(READ[2], 0) > 0)
    return checks, missing


def assess(case, phase, deltas, logs, events, objects, cache):
    write = phase == "write"
    try:
        proof = contract(case)
    except (ValueError, KeyError) as exc:
        return {"no_cache_errors": clean(deltas, logs), "connector_evidence": False}, [str(exc)]
    if proof.collector == "native_layers":
        checks, missing = native(phase, deltas, logs, objects, cache)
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
    required = proof.write_metrics if write else proof.read_metrics
    if proof.collector in ("layer", "block"):
        event = proof.collector + ("-save" if write else "-load")
        if event not in events:
            missing.append(event)
    elif proof.collector == "direct":
        if write and "direct-save" not in events:
            missing.append("SGLang Direct Linker offload completion")
        if not write and not complete_direct_load(events, case["tensor_parallel_size"]):
            missing.append("SGLang per-layer load evidence unavailable")
    elif proof.collector == "hicache":
        if not re.search(r"hicache_mem_layout\s*[=:]\s*['\"]?page_first\b", logs):
            missing.append("HiCache page_first runtime layout")
    else:
        missing.append("Unsupported evidence collector")
    for name in required:
        if name not in deltas:
            missing.append(name)
        else:
            checks[name] = deltas[name] > 0
    checks["connector_evidence"] = not missing
    return checks, missing
