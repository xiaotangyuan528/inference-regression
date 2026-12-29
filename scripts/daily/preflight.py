"""Host checks for assigned Ascend devices. No inference or model API calls."""
import json
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
from case_config import resolve
from safetensor_files import check_numbered_shards, checked_size
# Keep the public diagnostic functions used by the existing A2 probe.
from ascend_devices import cards, card_models, device_snapshot, release_state, snapshot
import checkpoints
import connector_adapters
import runtime_limits
from images import Catalog
import images
from host_paths import ENV_FILE, SITE, Problems, check_space, master_endpoint, mount_dir


def readable_file(path, root):
    if (root not in path.resolve().parents or not path.is_file()
            or not path.stat().st_size):
        return False
    # A read tests an actual mount without scanning hundreds of GiB of model data.
    with path.open("rb") as stream:
        return bool(stream.read(1))


def check_weights(folder, *, check_headers=False, inventory=None):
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
    if inventory is not None:
        names = sorted(str(path.relative_to(root)) for path in files)
        check_numbered_shards(names)
        inventory.extend(names)
    invalid = []
    size = 0
    for path in sorted(files):
        try:
            if readable_file(path, root):
                if check_headers and path.suffix != ".safetensors":
                    raise ValueError("文件头检查需要 safetensors 权重")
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
    if checkpoints.indexed(row.get("profile") or {}):
        # resolve() already matched every header to the index, just as it does at the Docker mount.
        if not issues:
            size = case["indexed_weight_bytes"]
    else:
        try:
            size = check_weights(root, check_headers=checkpoints.inspect_headers(row))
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


def master(path):
    with socket.create_connection(master_endpoint(path), timeout=5):
        pass


def available_host_bytes():
    # Docker's --shm-size is a limit on a private tmpfs. Host /dev/shm is unrelated.
    for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
        match = re.fullmatch(r"MemAvailable:\s+([0-9]+)\s+kB\s*", line)
        if match:
            return int(match[1]) * 1024
    raise ValueError("缺少 MemAvailable")


def hardware(row, archive):
    issues = []
    site = row.get("site", SITE)
    keys = "defaults" if row.get("legacy") else "resources"
    host = {}
    if "min_host_available_gib" in row:
        minimum = row["min_host_available_gib"]
        try:
            available = available_host_bytes()
            if available < minimum * 2**30:
                issues.append(f"主机可用内存 {available / 2**30:.2f} GiB，需要至少 {minimum} GiB")
            host.update(hostAvailableBytes=available, minHostAvailableGiB=minimum)
        except (OSError, ValueError):
            issues.append("无法从 /proc/meminfo 核对主机 MemAvailable")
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
        if "shared_hbm" in row and set(data["totalHBMmb"].values()) != {row["shared_hbm"]["totalMiB"]}:
            raise ValueError("NPU HBM 总量与已分配预算不一致")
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
    return {**data, **host}


def inspect(row, name, env, archive, catalog=None):
    site = row.get("site", SITE)
    profile = row["profile"]
    model = profile["model"]
    alias = row.get("image_alias") or profile.get("image", row["image"])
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
    service = connector_adapters.for_case(profile).master
    if service and row.get("master_policy") != "managed":
        try:
            master(row[service])
        except (OSError, ValueError, KeyError, OverflowError, TypeError):
            field = f"cases.{name}.mooncake" if row.get("legacy") else "mooncake"
            issues.append(f"Mooncake 配置或 Master 不可用。检查 {site} 的 {field}，"
                          f"以及 {row['mooncake']} 的 master_server_address 和 local_buffer_size")
    try:
        if row.get("image_error"):
            raise ValueError(row["image_error"])
        catalog = catalog or Catalog()
        catalog.prepare(image, row.get("image_source"), profile, env.get("UCM_DAILY_MC_SHA"),
                        local_only=bool(issues))
        if row.get("master_policy") == "managed" and not issues:
            catalog.once(("master", image), images.probe_master, image)
    except (ValueError, TypeError, KeyError, IndexError, OSError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "Docker 镜像检查或依赖探测失败"
        hint = row.get("image_hint") or f"核对 {site} 的 images.{alias}，填写固定成品镜像完整 ID"
        issues.append(f"镜像 {alias} 不可用（{reason}）。{hint}")
    if issues:
        raise Problems(issues)
    device_info.update(checkpoints.host_evidence(profile, case))
    return dict(weightBytes=size, modelConfigSha256=case["model_config_sha256"],
                checkpointQuantization=case["checkpoint_quantization"], imageRecipe=profile.get("image_recipe"),
                **device_info, engine=case["engine"], image=image,
                launchEnv=row.get("launch_env", {}), launchEnvSource=row.get("launch_env_source", {}),
                modelSource=row.get("model_source", "legacy"),
                limits=runtime_limits.describe(row) if "timeout_seconds" in row else {},
                model=case["model"], modelPath=str(row["model"]), connector=case["connector"],
                tpSize=case["tensor_parallel_size"], dpSize=case.get("data_parallel_size", 1),
                modelVariant=case["model_variant"], port=row["port"])
