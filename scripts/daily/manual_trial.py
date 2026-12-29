"""Set up one isolated, pinned Docker image and delegate execution to nightly.py."""
import argparse
import hashlib
import json
import tempfile
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile

import tc02_site as site
import checkpoints
import images
import plans
import preflight
import toolchain
import trial_image
import trial_budget
import trial_device
import trial_mooncake
import workspace
from engine_adapters import device_requirements

ROOT = plans.ROOT
# The signed-off ARM64 tools are independent of the older archive's framework and model.
TOOLS_URL = ("https://github.com/xiaotangyuan528/inference-regression/releases/download/"
             "tc02-a2-20261223.1/tc02-a2.tar")
TOOLS_SHA = "a275d40ded5ff1ab916a68bc73137affa4188c38731e282b2ffed89db080ea01"


def checkpoint(directory, row):
    """Prefer a complete root, then a unique valid snapshot up to two levels below it."""
    root = Path(directory).resolve()
    hint = "请用 --model 指定完整权重目录"
    if not root.is_dir() or root == root.parent:
        raise ValueError(f"模型目录 {root} 不存在或不可用。{hint}")
    found, errors = [], []
    # Walk canonical directories only. A vendor alias and its real folder count once.
    pending = [root]
    for depth in range(3):
        children = []
        for folder in pending:
            if (folder / "config.json").is_file():
                try:
                    preflight.check_model(dict(row, model=str(folder)), row["profile"]["id"], hint)
                except preflight.Problems as exc:
                    errors.append(str(exc))
                else:
                    if folder == root:
                        return root
                    found.append(folder)
            if depth < 2:
                children.extend(path for path in folder.iterdir()
                                if not path.is_symlink() and path.is_dir())
        pending = sorted(children)
    if not found:
        raise ValueError("\n".join(errors) or f"{root} 及两级子目录中未找到 config.json。{hint}")
    if len(found) > 1:
        raise ValueError(f"找到 {len(found)} 份可用权重（{'、'.join(map(str, found))}）。{hint}")
    return found[0]


def trial_checkpoint(row, override):
    """Accept a unique vendor snapshot below a model's own directory on a new station."""
    if override is not None:
        return checkpoint(override, row)
    root = Path(row["model"])
    profile = row["profile"]
    # A configured path, a broken link or a partial download must not silently
    # select a different set of weights. Only a missing default can use this alias.
    if (row.get("model_source") == "model_root/" + root.name and not root.exists()
            and not root.is_symlink() and profile.get("weight_format")
            and not profile.get("checkpoint", {}).get("id")):
        model_dir = root.parent / profile["model"]
        if model_dir != root and model_dir.is_dir() and not model_dir.is_symlink():
            print(f"默认目录 {root} 不存在，在 {model_dir} 核对权重格式和模型规格")
            return checkpoint(model_dir, row)
    return checkpoint(root, row)


def tool_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def cached_tools():
    import fcntl
    pool = workspace.ensure(workspace.resolved(os.environ).work / "cache/tools")
    target = pool / (TOOLS_SHA + ".tar")
    with workspace.lock(target.with_suffix(".lock")) as handle, tempfile.TemporaryDirectory(dir=pool) as tmp:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not workspace.safe(target):
            raise ValueError("不允许通过符号链接加载工具包")
        if target.is_file() and tool_digest(target) == TOOLS_SHA:
            print("复用已核对的 ARM64 工具归档。")
            return target
        archive = Path(tmp) / "tools.tar"
        print("下载固定版本的 ARM64 工具，约 237 MB。只提取工具文件。")
        cmd = ["curl", "-q", "-fLsS", "--proto", "=https", "--proto-redir", "=https",
               "--retry", "2", "--connect-timeout", "15", "--max-time", "1800", "-o", str(archive)]
        ca = os.getenv("UCM_CA_BUNDLE")
        if ca:
            cmd.extend(["--cacert", ca])
        result = subprocess.run([*cmd, TOOLS_URL])
        if result.returncode == 60 and not ca:
            print("工具下载证书不受信任，仅重试公开工具归档，并强制校验独立 SHA-256。")
            subprocess.run([*cmd, "-k", TOOLS_URL], check=True)
        else:
            result.check_returncode()
        if tool_digest(archive) != TOOLS_SHA:
            raise ValueError("工具归档 SHA-256 不符，未写入缓存")
        archive.replace(target)
        return target


def tools(work, archive):
    archive = archive or cached_tools()
    digest = hashlib.sha256()
    with archive.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        if digest.hexdigest() != TOOLS_SHA:
            raise ValueError("工具归档 SHA-256 不符。请取消 --tools-archive 或提供相同版本")
        stream.seek(0)
        target = work / "tools"
        target.mkdir()
        pins = toolchain.read()
        with tarfile.open(fileobj=stream, mode="r:") as bundle:
            for name in toolchain.packages(pins):
                entry = bundle.getmember("tc02-a2/tools/" + name)
                if not entry.isfile():
                    raise ValueError("无效工具文件 " + name)
                with bundle.extractfile(entry) as source, (target / name).open("xb") as output:
                    shutil.copyfileobj(source, output)
        (target / "dsh.sha256").write_text(pins["dsh_sha"] + "\n", encoding="ascii")
    return str(target)


def prepare_base(cache, image, source):
    if cache is None:
        try:
            return images.image_metadata(image, source)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            if exc.cmd[:2] != ["docker", "pull"]:
                raise
            cache = workspace.resolved(os.environ).work / "cache/images"
            print("Docker 拉取失败，改用终端网络下载同一镜像。")
    try:
        return images.image_metadata(image, source, pull=lambda i, s: trial_image.load_public_base(cache, i, s))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ValueError(f"{exc}。可复用原命令并追加 --image-cache {cache} 续传") from exc


def prepare_image(args, row, work, config, devices, store_sha=None):
    profile = row["profile"]
    imports = device_requirements(profile)
    native = row.get("launch_env", {}).get("UCM_ASCEND_INIT") == "image"
    base, source = images.pinned_spec(profile["base_image"])
    if args.image:
        pinned, _ = images.pinned_spec(args.image)
        try:
            images.Catalog().prepare(pinned, None, profile, store_sha)
        except ValueError as exc:
            raise ValueError(f"{exc}。请去掉 --image，按本用例配置准备成品镜像。") from exc
        os.environ["UCM_DAILY_IMAGE"] = pinned
    else:
        print("检查 A5 基础镜像，缺少时按 ARM64 摘要拉取", source)
        prepare_base(args.image_cache, base, source)
        os.environ["ENGINE_IMAGE"] = base
    if not (args.probe_device or args.prepare_image or store_sha):
        site.inputs(config, "--shared")
    if not args.prepare_image:
        # Fail before building tool/Store layers or starting a temporary Master.
        trial_device.probe(work, pinned if args.image else base, devices,
                           imports=imports, native=native, base=bool(imports and not args.image))
        if args.probe_device:
            return
    if args.image:
        return pinned
    os.environ["UCM_DAILY_TOOLS_DIR"] = tools(work, args.tools_archive)
    output = "kvclient-daily:trial-" + work.name.lower()
    subprocess.run(["bash", "scripts/build-daily-image.sh", "plain"], check=True,
                   env=dict(os.environ, OUTPUT_IMAGE=output))
    if store_sha:
        print("构建匹配插件的 Mooncake Store 和 Master", store_sha)
        image = trial_mooncake.build_store(output, output + "-mc", store_sha)
    else:
        image = subprocess.check_output(["docker", "image", "inspect", output, "--format", "{{.Id}}"],
                                        text=True, timeout=30).strip()
    pinned = images.Catalog().prepare(images.pinned_spec(image)[0], None, profile, store_sha)
    if imports and not args.prepare_image:
        trial_device.probe(work, pinned, devices, imports=imports, native=native)
    return pinned


def save_trial(path, spec, row, model, image=None):
    # Only --case selects a trial. The scheduled scope still comes from the unmodified suite.
    spec.pop("enabled_cases", None)
    if model:
        checkpoints.bind(spec, row["profile"], model)
    if image:
        spec["images"][row["image"]] = image
    with path.open("x", encoding="utf-8") as stream:
        json.dump(spec, stream, indent=2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("case")
    parser.add_argument("environment")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--tools-archive", type=Path)
    parser.add_argument("--image")
    parser.add_argument("--image-cache", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--plan", action="store_true")
    action.add_argument("--check", action="store_true")
    action.add_argument("--prepare-image", action="store_true")
    action.add_argument("--probe-device", action="store_true")
    action.add_argument("--inspect-model", action="store_true")
    args = parser.parse_args()
    work = ROOT.parent
    if (not re.fullmatch(r"[a-z0-9-]+\.[a-zA-Z0-9_-]+", work.name)
            or ROOT.name != "app" or (work / "nightly.json").exists()):
        raise ValueError("请通过独立试跑部署包创建新的工作目录")
    config = work / "nightly.json"
    layout = workspace.resolved(os.environ)
    os.environ.update(layout.environment())
    os.environ.update(UCM_INSTALL_CASE=args.case, UCM_INSTALL_ENVIRONMENT=args.environment,
                      UCM_INSTALL_MODE="script", UCM_INSTALL_NIGHTLY="1", UCM_INSTALL_NOTIFY="off",
                      UCM_DAILY_WHEEL_CHANNEL="nightly", UCM_NOTIFY_WHEN="off",
                      UCM_AUTO_BUILD="0", UCM_RC_PUBLISH="0", UCM_INSTALL_WORK_ROOT=str(layout.work))
    defaults = plans.read(ROOT / "config/install-defaults.json")[args.environment]
    if "shared_hbm_reserve_gib" in defaults:
        os.environ["UCM_SHARED_HBM_RESERVE_GIB"] = str(defaults["shared_hbm_reserve_gib"])
    spec = site.site_template("--shared")
    name, cfg, row = site.bootstrap_case(spec)
    profile = row["profile"]
    plugin = plans.ARTIFACT[profile["connector"]] == "mooncake"
    pin = None
    if plugin:
        pin = trial_mooncake.candidate(cfg)
        spec["artifacts"] = {"mooncake": {"source": "release", "version": pin["version"], "master": "managed"}}
    else:
        site.validate_wheel_scope(cfg)
    if name != args.case or "base_image" not in profile or profile.get("image_recipe"):
        raise ValueError("本入口只支持已固定原生基础镜像的单用例")
    channel = "Mooncake " + pin["version"] if plugin else "Nightly"
    print(f"{name} | {cfg['environment']} | script | {channel} | {profile['model']} | "
          f"TP{profile['tensor_parallel_size']} DP{profile.get('data_parallel_size', 1)} | 共享联调，不通知、不发布")
    command = [sys.executable, "-u", "scripts/daily/nightly.py", str(config), "--case", name, "--shared"]
    if args.plan:
        save_trial(config, spec, row, args.model, args.image)
        return subprocess.call([*command, "--plan"])
    store_sha = pin["store_sha"] if plugin else None
    needs_model = not (args.prepare_image or args.probe_device)
    if needs_model:
        model = trial_checkpoint(row, args.model)
        print("已核对权重与分词器", model)
        if args.inspect_model:
            print("TRIAL_MODEL=" + str(model))
            return 0
        os.environ["UCM_MODEL"] = str(model)
    for exe in ("docker", "bash", "curl", "tar", "sha256sum"):
        if not shutil.which(exe):
            raise ValueError("缺少宿主机命令 " + exe)
    if needs_model:
        if not shutil.which("npu-smi"):
            raise ValueError("缺少宿主机命令 npu-smi")
        if plugin:
            # Master and final Store image do not exist yet. Recheck them inside nightly.py.
            resources = {**cfg["defaults"], **row, "site": str(config)}
            archive = Path(os.environ["UCM_DAILY_ARCHIVE"])
            archive.mkdir(mode=0o700, parents=True, exist_ok=True)
            preflight.hardware(trial_budget.allocate(resources, os.environ), archive)
    devices = row.get("devices", cfg["defaults"]["devices"])
    image = prepare_image(args, row, work, config, devices, store_sha)
    if args.probe_device:
        return 0
    if args.prepare_image:
        print(f"TRIAL_IMAGE={image}\nIMAGE_READY=1 仅准备成品镜像，未执行模型或用例。")
        return 0
    save_trial(config, spec, row, model, image)
    print(f"TRIAL_IMAGE={image}\nTRIAL_CONFIG={config}\nTRIAL_REPORT_ROOT={os.environ['UCM_DAILY_ARCHIVE']}")
    with (work / "plan.json").open("x", encoding="utf-8") as stream:
        subprocess.run([*command, "--plan"], stdout=stream, check=True)
    plan = plans.read(work / "plan.json")
    case = plan["cases"][name]
    selected = plan["selection"]
    correct = (selected.get("source") == "release" and plan["artifactPolicies"]["mooncake"] == {
        **pin, "source": "release", "master": "managed"} if plugin else selected.get("source") == "nightly")
    if not (plan["enabledCases"] == [name] and plan["mode"] == "script"
            and correct and plan["environment"] == args.environment
            and case["model"] == str(model) and not case["exclusive"] and case["imagePinConfigured"]):
        raise ValueError("预览计划与单用例试跑配置不符")
    if args.check:
        command.append("--check")
    # The host can already be on tomorrow's date. Only the live trial needs a
    # trusted sample. The offline preview stays offline, and the timer is unchanged.
    if not plugin:
        command.append("--trial-github-clock")
    os.execv(sys.executable, command)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, tarfile.TarError) as exc:
        print("本次试跑准备未完成", exc, file=sys.stderr)
        sys.exit(2)
