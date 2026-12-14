"""Collect request-scoped evidence in an exclusive Linux Docker run."""
import ctypes
import os
import re
import struct

EXTERNAL = "vllm:external_prefix_cache_hits_total"
PREFETCH = "sglang:prefetched_tokens_total"
METRICS = (EXTERNAL, PREFETCH)
MC_ERROR = re.compile(r"KVClient (?:load|store|entry).*fail|failed to register buffer", re.I)


class FileReads:
    """Watch the actual cold-write objects, excluding unrelated warmup traffic."""
    def __init__(self, cache, keys):
        self.names = {}
        self.fd = None
        if not keys:
            return
        libc = ctypes.CDLL(None, use_errno=True)
        self.fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(), "inotify_init1")
        try:
            for name in keys:
                wd = libc.inotify_add_watch(self.fd, os.fsencode(cache / name), 1)  # IN_ACCESS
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
                if mask & 0x4000:
                    raise OSError("FAKE read event queue overflow")
                if mask & 1:
                    seen.add(self.names[wd])
        return sorted(seen)

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def assess(case, phase, deltas, logs, events, objects, cache):
    write = phase == "write"
    moon = case["connector"] == "mooncake"
    checks = {"no_cache_errors": not MC_ERROR.search(logs),
              "new_fake_objects" if write else "written_objects_read": bool(objects)}
    missing = []
    if moon:
        plugin = cache.parent / "runtime/plugin/lib/libkvclient_mooncake_plugin.so"
        if not re.search(r"Initialized external store:\s+" + re.escape(str(plugin)) + r"(?=\s|$)", logs):
            missing.append("KV Client Mooncake plugin initialization")
    elif not (re.search(r"AsuStore::TransProviderBackend to fake\b", logs, re.I)
              and f"AsuStore::FakeBackendPath to {cache}." in logs):
        missing.append("ASU Store FAKE path")
    required = []
    if case["engine"] == "vllm_ascend":
        event = ("layer" if case["layerwise"] else "block") + ("-save" if write else "-load")
        if event not in events:
            missing.append(event)
        if moon:
            if not write:
                required.append(EXTERNAL)
        else:
            required = ["ucm:save_bytes_total"] if write else ["ucm:ucm_hit_tokens_total", "ucm:load_bytes_total"]
    else:
        if not write:
            required.append(PREFETCH)
        if case["layerwise"]:
            # The pinned UnifiedCacheStore exposes batch page I/O. Its vLLM
            # namesake metrics cannot certify SGLang layer completion.
            missing.append("SGLang per-layer " + ("write" if write else "load") + " evidence unavailable")
        elif not re.search(r"hicache_mem_layout\s*[=:]\s*['\"]?page_first\b", logs):
            missing.append("HiCache page_first runtime layout")
    for name in required:
        if name not in deltas:
            missing.append(name)
        else:
            checks[name] = deltas[name] > 0
    return checks, missing
