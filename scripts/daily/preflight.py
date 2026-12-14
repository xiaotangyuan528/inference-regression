"""Host checks for exclusive Ascend Docker jobs. No inference or model API calls."""
import json
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
from case_config import resolve


def check_weights(folder):
    root = Path(folder).resolve()
    indexes = list(root.glob("*.safetensors.index.json"))
    if not indexes:
        indexes = list(root.glob("pytorch_model*.bin.index.json"))
    files = set()
    for index in indexes:
        mapping = json.loads(index.read_text())["weight_map"]
        if not isinstance(mapping, dict) or not mapping:
            raise ValueError("Invalid checkpoint index")
        names = mapping.values()
        files.update(root / name for name in names)
    if not indexes:
        files.update(root.glob("*.safetensors"))
        files.update(root.glob("pytorch_model*.bin"))
    if not files:
        raise ValueError("No model weights")
    for path in files:
        if root not in path.resolve().parents or not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Missing, empty or external weight shard: {path.name}")
    return sum(p.stat().st_size for p in files)


def cards(info, ids, minimum):
    idle = set(re.findall(r"No running processes found in NPU\s+(\d+)\b", info))
    stats = {}
    current = None
    for line in info.splitlines():
        head = re.match(r"\|\s*(\d+)\s+\S+\s*\|\s*OK\b", line)
        if head:
            current = head[1]
        elif current is not None:
            hbm = re.search(r"(\d+)\s*/\s*(\d+)\s*\|\s*$", line)
            if hbm:
                stats[current] = int(hbm[2]) - int(hbm[1])
                current = None
    for device in ids:
        if device not in idle or stats.get(device, -1) < minimum:
            raise ValueError(f"NPU {device} busy, unhealthy, insufficient HBM or unknown npu-smi format")
    return {i: stats[i] for i in ids}


def master(path):
    cfg = json.loads(Path(path).read_text())
    if not isinstance(cfg, dict) or not isinstance(cfg.get("master_server_address"), str):
        raise ValueError("Missing Mooncake Master address")
    if int(cfg.get("local_buffer_size", 0)) <= 0 or cfg.get("client_server_address") or cfg.get("enable_ssd_offload"):
        raise ValueError("Expected in-process Mooncake with positive buffer and no SSD offload")
    host, port = cfg["master_server_address"].rsplit(":", 1)
    with socket.create_connection((host.strip("[]"), int(port)), timeout=5):
        pass


def dependencies(image, case):
    modules = ["torch", "torch_npu", "yaml", "venv", "pip"]
    modules.extend(["vllm", "vllm_ascend"] if case["engine"] == "vllm_ascend" else ["sglang"])
    if case["connector"] == "mooncake":
        modules.append("mooncake")
    probe = """
import importlib.util, os, sys, shutil, platform
if sys.version_info[:2] != (3, 12) or platform.machine() != "aarch64":
    sys.exit("Expected CPython 3.12 on aarch64")
missing = [name for name in sys.argv[1:] if importlib.util.find_spec(name) is None]
if not os.access("/usr/bin/env", os.X_OK):
    missing.append("/usr/bin/env")
missing += [name for name in ("bash", "git", "timeout", "curl", "sha256sum", "flock", "setsid",
                            "ps", "awk", "grep", "tar", "tee", "realpath")
            if not shutil.which(name)]
if missing:
    sys.exit("Missing dependencies: " + ", ".join(missing))
"""
    subprocess.run(["docker", "run", "--rm", "--network", "none", "--entrypoint", "python",
                    image, "-c", probe, *modules], timeout=60, check=True)


def image_spec(spec):
    if isinstance(spec, str):
        return spec, None
    if not isinstance(spec, dict) or set(spec) != {"id", "source"}:
        raise ValueError("Specify an image ID, or an id/source mapping")
    source = spec["source"]
    # Never pull floating tags. The registry digest and the local image ID are distinct.
    if not isinstance(source, str) or not re.fullmatch(
            r"[a-z0-9][a-z0-9.-]*(?::[0-9]+)?/[a-z0-9][a-z0-9._/-]*@sha256:[0-9a-f]{64}", source):
        raise ValueError("Expected registry/repository@sha256:<64 hex digits>")
    return spec["id"], source


def image_metadata(image, source):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Pin the complete local Docker image ID")
    command = ["docker", "image", "inspect", image]
    try:
        raw = subprocess.check_output(command, stderr=subprocess.PIPE, timeout=30)
    except subprocess.CalledProcessError as error:
        if not source or b"no such" not in (error.stderr or b"").lower():
            raise ValueError("Cannot inspect pinned Docker image. Check local ID and daemon.") from error
        image_spec({"id": image, "source": source})
        subprocess.run(["docker", "pull", source], timeout=1800, check=True)
        raw = subprocess.check_output(["docker", "image", "inspect", source], timeout=30)
    metadata = json.loads(raw)[0]
    if not isinstance(metadata, dict) or not isinstance(metadata.get("Config"), dict):
        raise ValueError("Invalid Docker inspect result")
    if metadata["Id"] != image or metadata["Architecture"] != "arm64":
        raise ValueError("Expected pinned ARM64 image")
    return metadata


def inspect(row, name, env, archive):
    image = row["image"]
    metadata = image_metadata(image, row.get("image_source"))
    case = resolve(name, row["model"], row["devices"], variant=row.get("variant", "default"))
    dependencies(image, case)
    size = check_weights(row["model"])
    if shutil.disk_usage(archive).free < row["min_disk_gib"] * 2**30:
        raise ValueError("Insufficient archive space")
    ids = row["devices"].split(",")
    for device in ["davinci_manager", "hisi_hdc", *("davinci" + i for i in ids)]:
        if not Path("/dev", device).is_char_device():
            raise ValueError("Missing device: " + device)
    info = subprocess.check_output(["npu-smi", "info"], text=True, timeout=30)
    free = cards(info, ids, row["min_free_hbm_mb"])
    if not Path("/usr/local/Ascend/driver").is_dir():
        raise ValueError("Missing Ascend driver mount")
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", row["port"]))
    if case["connector"] == "mooncake":
        labels = metadata["Config"].get("Labels") or {}
        if not isinstance(labels, dict) or labels.get("kvclient.mooncake.commit") != env["UCM_DAILY_MC_SHA"]:
            raise ValueError("Image Mooncake revision mismatch")
        master(row["mooncake"])
    return dict(weightBytes=size, freeHBMmb=free, engine=case["engine"], image=image,
                model=case["model"], connector=case["connector"], tpSize=case["tensor_parallel_size"],
                modelVariant=case["model_variant"], port=row["port"])
