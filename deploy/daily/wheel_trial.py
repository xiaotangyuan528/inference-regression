"""Isolated single-case trial of a read-only Wheel or Mooncake candidate (.pyz)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

import workspace


def unpack(package, work, settings):
    for name in ("framework.bundle", "pyyaml.zip"):
        payload = package.read(name)
        if hashlib.sha256(payload).hexdigest() != settings["files"][name]:
            raise ValueError("部署包校验失败 " + name)
        (work / name).write_bytes(payload)
    app = work / "app"
    subprocess.run(["git", "clone", "--quiet", "--no-local", "--single-branch",
                    "--branch", settings["branch"], str(work / "framework.bundle"), str(app)], check=True)
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=app, text=True).strip()
    if actual != settings["commit"]:
        raise ValueError("运行代码版本与部署包不符")
    (app / ".daily-deps").mkdir()
    (work / "pyyaml.zip").rename(app / ".daily-deps/pyyaml.zip")
    return app


def inspect_models(package, settings):
    """An inventory kit never enters the inference launcher, even with no arguments."""
    with tempfile.TemporaryDirectory(prefix="kv-models-") as tmp:
        app = unpack(package, Path(tmp), settings)
        print("MODEL_FRAMEWORK=" + settings["commit"], flush=True)
        return subprocess.call([sys.executable, "-I", "-B", "-u", str(app / "scripts/daily/inspect_models.py"),
                                settings["environment"], *sys.argv[1:]])


def main():
    if sys.version_info < (3, 9):
        raise ValueError("需要 Python 3.9 或以上版本")
    os.umask(0o077)
    with zipfile.ZipFile(sys.argv[0]) as package:
        settings = json.loads(package.read("trial.json"))
    allowed = {"UCM_CA_BUNDLE", "UCM_DOCKER_WORK_ROOT", "UCM_DAILY_ARCHIVE"}
    if settings.get("batch"):
        allowed.update({"UCM_DAILY_GITHUB_USER", "UCM_DAILY_GITHUB_TOKEN_FILE"})
    for key in list(os.environ):
        if ((key.startswith("UCM_") and key not in allowed) or key.startswith("GIT_")
                or key in {"GH_TOKEN", "GITHUB_TOKEN", "HARNESS_ALLOW_INSECURE_TLS", "PYTHONPATH",
                           "ENGINE_IMAGE", "OUTPUT_IMAGE"}):
            os.environ.pop(key)
    os.environ.update(GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1")
    with zipfile.ZipFile(sys.argv[0]) as package:
        if settings["case"] is None and not settings.get("batch"):
            sys.exit(inspect_models(package, settings))
    parser = argparse.ArgumentParser(description="独立运行 Docker 用例，不修改当前站点或定时器")
    parser.add_argument("--work-root", type=Path, help="本次试跑的工作目录，默认沿用站点或 /home/kvclient-daily")
    if settings.get("batch"):
        actions = parser.add_mutually_exclusive_group()
        for action in ("plan", "check", "run"):
            actions.add_argument("--" + action, action="store_const", const=action, dest="action")
        actions.add_argument("--report", metavar="BATCH")
        args = parser.parse_args()
        if not args.action and not args.report:
            args.action = "plan"
        return run(args, settings, temporary=bool(args.report or args.action == "plan"))
    parser.add_argument("--model", type=Path, help="模型根目录或包含 config.json 的权重目录")
    parser.add_argument("--tools-archive", type=Path, help="复用已下载的同版本工具归档，仍校验摘要")
    parser.add_argument("--image", help="复用上次本用例生成的完整成品镜像 ID")
    parser.add_argument("--image-cache", type=Path, help="缺少基础镜像时通过终端网络下载到本目录并导入 Docker，支持续传")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="只做环境和取包预检，不启动推理")
    mode.add_argument("--plan", action="store_true", help="只预览配置，不联网、不访问 Docker 或 NPU")
    mode.add_argument("--prepare-image", action="store_true", help="只准备或核验成品镜像，不读权重、不占卡")
    mode.add_argument("--probe-device", action="store_true", help="单卡验证镜像初始化和引擎依赖，不读模型、不建 Store、不执行推理")
    mode.add_argument("--inspect-model", action="store_true", help="只核对权重和分词器，不联网、不启动容器")
    args = parser.parse_args()
    if args.image and (args.tools_archive or args.image_cache):
        parser.error("复用成品镜像无需指定工具归档或镜像缓存")
    if args.probe_device and (args.tools_archive or args.model):
        parser.error("单卡验证无需 --model 或 --tools-archive")
    if not shutil.which("git"):
        raise ValueError("缺少 git")
    return run(args, settings, temporary=args.plan or args.inspect_model)


def run(args, settings, *, temporary):
    roots = {"UCM_DOCKER_WORK_ROOT": str(args.work_root)} if args.work_root else dict(os.environ)
    roots.setdefault("UCM_DOCKER_WORK_ROOT", settings["parent"])
    layout = workspace.resolved(roots)
    os.environ.update(layout.environment())
    if temporary:
        with tempfile.TemporaryDirectory(prefix="kv-preview.") as temp:
            return launch(args, settings, Path(temp), readonly=True)
    work = layout.package(settings["prefix"])
    print("TRIAL_WORK=" + str(work), flush=True)
    return launch(args, settings, work)


def launch(args, settings, work, readonly=False):
    with zipfile.ZipFile(sys.argv[0]) as package:
        app = unpack(package, work, settings)
    print("TRIAL_FRAMEWORK=" + settings["commit"], flush=True)
    if settings.get("batch"):
        params = [sys.executable, "-B", "-u", "scripts/daily/manual_batch.py", settings["batch"]]
        params.extend(["--report", args.report] if args.report else ["--" + args.action])
        if readonly:
            return subprocess.call(params, cwd=app)
        os.chdir(app)
        os.execv(sys.executable, params)
    params = [sys.executable, "-B", "-u", "scripts/daily/manual_trial.py",
              settings["case"], settings["environment"]]
    for flag, path in (("--model", args.model), ("--tools-archive", args.tools_archive),
                       ("--image-cache", args.image_cache)):
        if path:
            params.extend([flag, str(path.absolute())])
    if args.image:
        params.extend(["--image", args.image])
    for action in ("plan", "check", "prepare_image", "inspect_model", "probe_device"):
        if getattr(args, action):
            params.append("--" + action.replace("_", "-"))
    if readonly:
        return subprocess.call(params, cwd=app)
    os.chdir(app)
    os.execv(sys.executable, params)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        print("无法准备独立试跑目录", exc, file=sys.stderr)
        sys.exit(2)
