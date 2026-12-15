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
from images import Catalog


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


def inspect(row, name, env, archive, catalog=None):
    image = row["image"]
    case = resolve(name, row["model"], row["devices"], variant=row.get("variant", "default"))
    (catalog or Catalog()).prepare(image, row.get("image_source"), case, env.get("UCM_DAILY_MC_SHA"))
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
        master(row["mooncake"])
    return dict(weightBytes=size, freeHBMmb=free, engine=case["engine"], image=image,
                model=case["model"], connector=case["connector"], tpSize=case["tensor_parallel_size"],
                modelVariant=case["model_variant"], port=row["port"])
