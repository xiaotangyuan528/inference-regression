"""Host checks for assigned Ascend devices. No inference or model API calls."""
import json
import math
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
from case_config import resolve
from a2_weights import checked_size
import npu_policy
import checkpoints
import runtime_limits
from images import Catalog
from host_paths import ENV_FILE, SITE, Problems, check_space, master_endpoint, mount_dir


def readable_file(path, root):
    if (root not in path.resolve().parents or not path.is_file()
            or not path.stat().st_size):
        return False
    # A read tests an actual mount without scanning hundreds of GiB of model data.
    with path.open("rb") as stream:
        return bool(stream.read(1))


def check_weights(folder, *, check_headers=False):
    root = Path(folder).resolve()
    indexes = list(root.glob("*.safetensors.index.json")) or list(root.glob("pytorch_model*.bin.index.json"))
    if check_headers and len(indexes) > 1:
        raise ValueError("模型目录中存在多套权重索引，请使用独立的 W8A8 目录")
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
                if check_headers and path.suffix != ".safetensors":
                    raise ValueError("W8A8 需要 safetensors 权重")
                size += checked_size(path) if check_headers else path.stat().st_size
                continue
        except (OSError, ValueError, RuntimeError):
            pass
        invalid.append(str(path.relative_to(root)))
    if invalid:
        raise ValueError(f"有 {len(invalid)} 个权重分片缺失、损坏、不可读或在挂载目录外，"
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
        case = resolve(name, str(path), row["devices"], variant=row.get("variant"),
                       profile=row.get("profile"))
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "无法读取配置"
        issues.append(f"{path}/config.json 或量化描述校验失败（{reason}）。{hint}")
    try:
        size = check_weights(root, check_headers=checkpoints.FORMATS[row.get("variant", "default")].inspect_headers)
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


def snapshot(info, ids, minimum, policy=None):
    """Read free HBM and host PIDs from the same npu-smi sample, including the 26.x PID column."""
    policy = policy or {}
    npu_policy.validate(policy)
    exclusive = policy.get("exclusive", True)
    fraction = max(policy.get(field, 0) for field, _ in npu_policy.BUDGETS.values())
    idle = set(re.findall(r"No running processes found in NPU\s+(\d+)\b", info))
    pids = {device: set() for device in ids}
    stats = {}
    current = None
    for line in info.splitlines():
        proc = re.match(r"\|\s*(\d+)\s+\d+\s*\|\s*([1-9]\d*)\s*\|\s*[^|]+\|\s*\d+\s*\|", line)
        if proc:
            if proc[1] in pids:
                pids[proc[1]].add(int(proc[2]))
            current = None
            continue
        head = re.match(r"\|\s*(\d+)\s+[\w.-]+\s*\|\s*(\S+)", line)
        if head:
            current = head[1] if head[2] == "OK" else None
        elif current is not None:
            hbm = re.search(r"(\d+)\s*/\s*(\d+)\s*\|\s*$", line)
            if hbm:
                total, used = int(hbm[2]), int(hbm[1])
                if current in ids and (current in stats or not 0 <= used < total):
                    raise ValueError(f"NPU {current} HBM 数据无效或重复")
                stats[current] = (total - used, total)
                current = None
    free = {}
    problems = []
    for device in ids:
        if device not in stats:
            problems.append(f"NPU {device} 健康异常或 HBM 信息缺失")
            continue
        free[device], total = stats[device]
        # A conservative admission check. The engine measures its own usable memory at startup.
        required = max(minimum, math.ceil(total * fraction))
        if free[device] < required:
            problems.append(f"NPU {device} 剩余 {free[device]} MB，需要 {required} MB")
        if (device in idle) == bool(pids[device]):
            problems.append(f"NPU {device} 进程表缺失或冲突")
        elif exclusive and pids[device]:
            problems.append(f"NPU {device} 有 {len(pids[device])} 个进程，独占模式要求空闲")
    if problems:
        raise ValueError("；".join(problems))
    return dict(freeHBMmb=free, cardModels=card_models(info, ids), exclusive=exclusive,
                devicePids={device: sorted(values) for device, values in pids.items()})


def cards(info, ids, minimum):
    """Legacy model probes always require idle devices."""
    return snapshot(info, ids, minimum)["freeHBMmb"]


def card_models(info, ids):
    models = dict(re.findall(r"^\|\s*(\d+)\s+([A-Za-z0-9_-]+)\s*\|\s*OK\b", info, re.M))
    return {i: models.get(i, "unknown") for i in ids}


def device_snapshot(info, row):
    policy = row.get("profile", {}).get("npu_policy", {})
    if row.get("exclusive", True) is not policy.get("exclusive", True):
        raise ValueError("站点与用例的 NPU 共享策略不一致")
    ids = row["devices"].split(",")
    data = snapshot(info, ids, row["min_free_hbm_mb"], policy)
    expected = row.get("card_model")
    if expected and any(model != expected for model in data["cardModels"].values()):
        raise ValueError(f"分配卡型号与 {expected} 不一致，请核对 resources.card_model")
    return data


def release_state(run, row, before=None):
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
            observed = device_snapshot(info, row)
            if not observed["exclusive"]:
                previous = (before or {}).get("devicePids", {})
                if not all(device in previous for device in ids):
                    return {"status": "missing-process-baseline"}
                # Existing processes may finish. Never kill or assume ownership of unfamiliar PIDs.
                if any(set(observed["devicePids"][i]) - set(previous[i]) for i in ids):
                    state = "unverified-new-processes"
                    continue
            return dict(status="observed", containerRemoved=True, **observed)
        except (OSError, subprocess.SubprocessError):
            state = "unverified"
        except ValueError:
            state = "cards-not-confirmed-idle" if row.get("exclusive", True) else "shared-cards-unverified"
    return {"status": state}


def master(path):
    with socket.create_connection(master_endpoint(path), timeout=5):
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
        data = device_snapshot(info, row)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "无法执行 npu-smi info"
        issues.append(f"{reason}。检查驱动及 {site} 的 {keys}.devices、{keys}.exclusive、"
                      f"{keys}.min_free_hbm_mb 和引擎显存比例")
    try:
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", row["port"]))
    except (OSError, OverflowError):
        issues.append(f"端口 127.0.0.1:{row['port']} 不可用。检查占用或修改 {site} 的 defaults.port")
    if issues:
        raise Problems(issues)
    return data


def inspect(row, name, env, archive, catalog=None):
    site = row.get("site", SITE)
    profile = row["profile"]
    model = profile["model"]
    alias = row.get("image_alias", profile["image"])
    image = row["image"]
    key = f"cases.{name}.model" if row.get("legacy") else checkpoints.hint(profile)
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
                launchEnv=row.get("launch_env", {}), launchEnvSource=row.get("launch_env_source", {}),
                modelSource=row.get("model_source", "legacy"),
                limits=runtime_limits.describe(row) if "timeout_seconds" in row else {},
                model=case["model"], modelPath=str(row["model"]), connector=case["connector"],
                tpSize=case["tensor_parallel_size"], modelVariant=case["model_variant"], port=row["port"])
