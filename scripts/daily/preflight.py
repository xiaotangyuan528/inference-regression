"""Host checks for exclusive Ascend Docker jobs. No inference or model API calls."""
import json
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
from case_config import resolve
from images import Catalog
from host_paths import ENV_FILE, SITE, Problems, check_space, mount_dir


def readable_file(path, root):
    if (root not in path.resolve().parents or not path.is_file()
            or not path.stat().st_size):
        return False
    # A read tests an actual mount without scanning hundreds of GiB of model data.
    with path.open("rb") as stream:
        return bool(stream.read(1))


def check_weights(folder):
    root = Path(folder).resolve()
    indexes = list(root.glob("*.safetensors.index.json")) or list(root.glob("pytorch_model*.bin.index.json"))
    files = set()
    for index in indexes:
        try:
            if not readable_file(index, root):
                raise ValueError
            mapping = json.loads(index.read_text(encoding="utf-8"))["weight_map"]
            if not isinstance(mapping, dict) or not mapping:
                raise ValueError
            for name in set(mapping.values()):
                if (not isinstance(name, str) or not name or Path(name).is_absolute()
                        or ".." in Path(name).parts or not name.isprintable()):
                    raise ValueError
                files.add(root / name)
        except (KeyError, TypeError, ValueError, OSError):
            raise ValueError(f"权重索引 {index.name} 无效，请补齐本模型原始索引和对应分片") from None
    if not indexes:
        files.update(root.glob("*.safetensors"))
        files.update(root.glob("pytorch_model*.bin"))
        if any(re.search(r"-\d+-of-\d+\.", file.name) for file in files):
            raise ValueError("分片权重缺少 *.safetensors.index.json 或 pytorch_model*.bin.index.json")
    if not files:
        raise ValueError("未找到模型权重（weights），需要 .safetensors 或 pytorch_model*.bin")
    invalid = []
    size = 0
    for path in sorted(files):
        try:
            if readable_file(path, root):
                size += path.stat().st_size
                continue
        except (OSError, ValueError, RuntimeError):
            pass
        invalid.append(str(path.relative_to(root)))
    if invalid:
        raise ValueError(f"有 {len(invalid)} 个权重分片缺失、为空、不可读或在挂载目录外，"
                         + "、".join(invalid[:6]) + ("…" if len(invalid) > 6 else ""))
    return size


def check_model(row, name, hint):
    path = Path(row["model"])
    try:
        root = mount_dir(path).resolve()
    except (OSError, ValueError, RuntimeError):
        raise Problems([f"找不到可读的模型目录 {path}。{hint}"]) from None
    issues = []
    try:
        if not readable_file(root / "config.json", root):
            raise ValueError("缺少可读且非空的 config.json")
        case = resolve(name, str(path), row["devices"], variant=row.get("variant", "default"),
                       profile=row.get("profile"))
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "无法读取配置"
        issues.append(f"{path}/config.json 校验失败（{reason}）。{hint}")
    try:
        size = check_weights(root)
    except (OSError, ValueError, RuntimeError) as exc:
        issues.append(f"{path} 权重检查失败（{exc}）。{hint}")
    try:
        if not any(readable_file(root / file, root) for file in
                   ("tokenizer.json", "tokenizer.model", "tokenizer.model.v3", "spiece.model",
                    "vocab.json", "vocab.txt", "tiktoken.model")) and not any(
                        readable_file(p, root) for p in root.glob("*.tiktoken")):
            issues.append(f"{path} 缺少可读的分词器文件，如 tokenizer.json 或 tokenizer.model。{hint}")
    except (OSError, RuntimeError):
        issues.append(f"{path} 分词器文件不可读。{hint}")
    if issues:
        raise Problems(issues)
    return case, size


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


def card_models(info, ids):
    models = dict(re.findall(r"^\|\s*(\d+)\s+([A-Za-z0-9_-]+)\s*\|\s*OK\b", info, re.M))
    return {i: models.get(i, "unknown") for i in ids}


def release_state(run, row):
    """Observe the labelled --rm container and assigned cards after exit. Never stop another task."""
    if not re.fullmatch(r"[a-f0-9-]{36}", run):
        return {"status": "unverified"}
    ids = row["devices"].split(",")
    for delay in (0, 2, 3):
        if delay:
            time.sleep(delay)
        try:
            containers = subprocess.check_output(
                ["docker", "ps", "-aq", "--filter", "label=kvclient.daily.run=" + run],
                text=True, timeout=15, stderr=subprocess.DEVNULL)
            if containers.strip():
                state = "container-still-present"
                continue
            info = subprocess.check_output(["npu-smi", "info"], text=True, timeout=30,
                                           stderr=subprocess.DEVNULL)
            free = cards(info, ids, row["min_free_hbm_mb"])
            return dict(status="observed", containerRemoved=True, freeHBMmb=free,
                        cardModels=card_models(info, ids))
        except (OSError, subprocess.SubprocessError):
            state = "unverified"
        except ValueError:
            state = "cards-not-confirmed-idle"
    return {"status": state}


def master(path):
    cfg = json.loads(Path(path).read_text())
    if not isinstance(cfg, dict) or not isinstance(cfg.get("master_server_address"), str):
        raise ValueError("Missing Mooncake Master address")
    if int(cfg.get("local_buffer_size", 0)) <= 0 or cfg.get("client_server_address") or cfg.get("enable_ssd_offload"):
        raise ValueError("Expected in-process Mooncake with positive buffer and no SSD offload")
    host, port = cfg["master_server_address"].rsplit(":", 1)
    with socket.create_connection((host.strip("[]"), int(port)), timeout=5):
        pass


def hardware(row, archive):
    issues = []
    site = row.get("site", SITE)
    keys = "defaults" if row.get("legacy") else "resources"
    try:
        check_space(archive, row["min_disk_gib"])
    except (OSError, ValueError) as exc:
        issues.append(f"报告目录 {archive} 不可用（{exc}）。检查 {ENV_FILE} 的 UCM_DAILY_ARCHIVE "
                      f"和 {site} 的 {keys}.min_disk_gib")
    ids = row["devices"].split(",")
    expected = ["davinci_manager", "hisi_hdc", *("davinci" + i for i in ids)]
    missing = ["/dev/" + device for device in expected if not Path("/dev", device).is_char_device()]
    if missing:
        issues.append("缺少设备 " + "、".join(missing) + f"。检查宿主机驱动及 {site} 的 {keys}.devices")
    driver = Path("/usr/local/Ascend/driver")
    try:
        if not any(mount_dir(driver).iterdir()):
            raise ValueError
    except (OSError, ValueError):
        issues.append(f"驱动目录 {driver} 不存在、不可读或为空。请在宿主机恢复该固定挂载源")
    try:
        info = subprocess.check_output(["npu-smi", "info"], text=True, timeout=30, stderr=subprocess.DEVNULL)
        free = cards(info, ids, row["min_free_hbm_mb"])
        expected = row.get("card_model")
        if expected and any(model != expected for model in card_models(info, ids).values()):
            issues.append(f"分配卡型号与 {expected} 不一致，请检查 {site} 的 {keys}.card_model 和 {keys}.devices")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "无法执行 npu-smi info"
        issues.append(f"{reason}。检查卡是否空闲、驱动是否正常及 {site} 的 "
                      f"{keys}.devices 和 {keys}.min_free_hbm_mb")
    try:
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", row["port"]))
    except (OSError, OverflowError):
        issues.append(f"端口 127.0.0.1:{row['port']} 不可用。检查占用或修改 {site} 的 defaults.port")
    if issues:
        raise Problems(issues)
    return dict(freeHBMmb=free, cardModels=card_models(info, ids))


def inspect(row, name, env, archive, catalog=None):
    site = row.get("site", SITE)
    profile = row["profile"]
    model = profile["model"]
    alias = row.get("image_alias", profile["image"])
    image = row["image"]
    key = f"cases.{name}.model" if row.get("legacy") else f'models["{model}"]'
    model_hint = row.get("model_hint") or f"请补齐模型文件或修改 {site} 的 {key}，填写模型完整目录"
    issues = []
    try:
        case, size = check_model(row, name, model_hint)
    except Problems as exc:
        issues.extend(exc.issues)
    try:
        device_info = hardware(row, archive)
    except Problems as exc:
        issues.extend(exc.issues)
    if profile["connector"] == "mooncake":
        try:
            master(row["mooncake"])
        except (OSError, ValueError, KeyError, OverflowError, TypeError):
            field = f"cases.{name}.mooncake" if row.get("legacy") else "mooncake"
            issues.append(f"Mooncake 配置或 Master 不可用。检查 {site} 的 {field}，"
                          f"以及 {row['mooncake']} 的 master_server_address 和 local_buffer_size")
    try:
        if row.get("image_error"):
            raise ValueError(row["image_error"])
        (catalog or Catalog()).prepare(image, row.get("image_source"), profile, env.get("UCM_DAILY_MC_SHA"),
                                       local_only=bool(issues))
    except (ValueError, TypeError, KeyError, IndexError, OSError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "Docker 镜像检查或依赖探测失败"
        hint = row.get("image_hint") or f"核对 {site} 的 images.{alias}，填写固定成品镜像完整 ID"
        issues.append(f"镜像 {alias} 不可用（{reason}）。{hint}")
    if issues:
        raise Problems(issues)
    return dict(weightBytes=size, **device_info, engine=case["engine"], image=image,
                model=case["model"], modelPath=str(row["model"]), connector=case["connector"],
                tpSize=case["tensor_parallel_size"], modelVariant=case["model_variant"], port=row["port"])
