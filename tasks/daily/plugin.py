"""Install the verified Mooncake plugin bundle without using an image fallback."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import sys
import tarfile

PLUGIN = "lib/libkvclient_mooncake_plugin.so"
MEMBERS = {PLUGIN, "lib/libkv_client.so", "lib/libkv_transport.so", "lib/libkv_metrics.so",
           "kv_semantics/metrics/kv_metrics.yaml"}


def install(job):
    manifest = json.loads((job / "mooncake-result.json").read_text())
    bundle, = (job / "dist").glob("*.tar.gz")
    if bundle.name != manifest["filename"] or hashlib.sha256(bundle.read_bytes()).hexdigest() != manifest["sha256"]:
        raise ValueError("Mooncake bundle does not match the download manifest")
    runtime = job / "runtime"
    runtime.mkdir(exist_ok=True)
    payloads, seen = inspect_bundle(bundle)
    (runtime / "plugin").mkdir()
    for name, data in payloads.items():
        target = runtime / "plugin" / name
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(data)
    (runtime / "plugin-files.json").write_text(json.dumps(seen, indent=2))


def inspect_bundle(bundle):
    """The host cache and the container installer admit the same members and ELF architecture."""
    with tarfile.open(bundle, "r:gz") as archive:
        seen = {}
        payloads = {}
        for member in archive:
            name = member.name
            if (not member.isfile() or name not in MEMBERS or name in seen
                    or not 0 < member.size <= 128 * 1024 * 1024):
                raise ValueError(f"Invalid plugin archive entry: {name}")
            data = archive.extractfile(member).read()
            if name.endswith(".so") and (data[:6] != b"\x7fELF\x02\x01" or data[16:20] != b"\x03\x00\xb7\x00"):
                raise ValueError(f"Expected AArch64 ELF shared library: {name}")
            payloads[name] = data
            seen[name] = hashlib.sha256(data).hexdigest()
        if set(seen) != MEMBERS:
            raise ValueError("Missing Mooncake SDK libraries or metrics config")
    return payloads, seen


def verify(job):
    runtime = job / "runtime"
    hashes = json.loads((runtime / "plugin-files.json").read_text())
    if set(hashes) != MEMBERS:
        raise ValueError("Invalid plugin file list")
    for name, digest in hashes.items():
        path = runtime / "plugin" / name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Plugin file mismatch: {name}")
    return runtime / "plugin" / PLUGIN


if __name__ == "__main__":
    job = Path(os.environ["RUN_OUTPUT"])
    if sys.argv[1] == "install":
        install(job)
    path = verify(job)
    if sys.argv[1] == "check":
        import yaml
        from mooncake import _store
        from mooncake.store import MooncakeDistributedStore
        marker = Path(_store.__file__).with_name("kvclient-mooncake.commit")
        if marker.read_text().strip() != os.environ["UCM_DAILY_MC_SHA"]:
            raise ValueError("Mooncake Store and plugin header revisions differ")
        from acl.rt import memcpy
        case = json.loads(Path(os.environ["UCM_CASE_PROFILE"]).read_text())
        __import__("sglang" if case["engine"] == "sglang" else "vllm")
        ctypes.CDLL(str(path)).mooncake_external_store_get_api
        print("PLUGIN_ABI_SYMBOL_OK", path)
