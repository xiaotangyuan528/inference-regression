"""Entry point of update-tc02.pyz. The framework bundle travels inside the same file."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from zipfile import ZipFile, BadZipFile

ROOT = Path("/opt/inference-regression")
SITE = Path("/etc/ucm-daily")
# Only releases explicitly approved by the kit builder may be upgraded.
PARSER = "a39839e08cdc76f859303c6eed20e83b44c83cf5b81e7b6cef71d91abf31a416"


def git(root, *args):
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.check_output(["git", "-C", root, "-c", "core.hooksPath=/dev/null", *args],
                                   env=clean, text=True, timeout=90).strip()


def read_kit(path):
    if path.is_dir():
        # Only used by the verified install.py tar, never the installed checkout.
        data = (path / "framework.bundle").read_bytes()
        pins = json.loads((path / "pins.json").read_bytes())
        if pins["target"] != (path / "framework-commit.txt").read_text().strip():
            raise ValueError("安装与升级目标提交不一致")
    else:
        with ZipFile(path) as archive:
            data = archive.read("framework.bundle")
            pins = json.loads(archive.read("pins.json"))
    if (not isinstance(pins.get("bases"), list) or not pins["bases"]
            or any(not isinstance(base, str) or not re.fullmatch("[0-9a-f]{40}", base) for base in pins["bases"])
            or not re.fullmatch("[0-9a-f]{40}", pins["target"]) or sha256(data).hexdigest() != pins["bundle"]
            or any(pins.get(key) is not None and not re.fullmatch("[0-9a-f]{64}", pins[key])
                   for key in ("wheel", "mooncake"))):
        raise ValueError("更新包校验失败")
    return pins, data


def validate_binding(root, target, bundle, config, model, add_case=None, changes=(), site_plan=None):
    """Read only the verified incoming revision. Do not change the installed checkout on bad weights."""
    checkout = bundle.parent / "preview"
    git(root, "clone", "--quiet", "--no-checkout", str(bundle), str(checkout))
    git(checkout, "checkout", "--detach", "--quiet", target)
    (checkout / ".daily-deps").mkdir()
    shutil.copyfile(root / ".daily-deps/pyyaml.zip", checkout / ".daily-deps/pyyaml.zip")
    proposed = bundle.parent / "nightly.json"
    action = "site-plan" if site_plan else "add-case" if add_case else "check-upgrade"
    command = [sys.executable, "-B", str(checkout / "scripts/daily/tc02_site.py"),
               action, str(config), str(proposed)]
    if site_plan:
        command.extend((site_plan, *changes))
    elif add_case:
        command.extend((*add_case, *changes))
    else:
        if "--follow-latest" in changes:
            command.append("--follow-latest")
        if model:
            command.extend(model if isinstance(model, list) else [model])
    if subprocess.run(command, cwd=checkout, timeout=300).returncode:
        raise ValueError("用例或权重检查未通过，原代码和站点配置保持不变")
    return proposed.read_bytes() if model or add_case or site_plan else None


def upgrade(root, target, data, *, site=None, model=None, bases=(), add_case=None, changes=(), site_plan=None):
    if root.is_symlink() or (root / ".git").is_symlink() or not (root / ".git").is_dir():
        raise ValueError("缺少已有的普通 Git 站点目录，请使用首次安装包")
    current = git(root, "rev-parse", "HEAD")
    if current not in set(bases) | {target} or git(root, "status", "--porcelain"):
        raise ValueError("当前版本不匹配或存在本地修改，已保留工作区")
    if current == target and site is None:
        return
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "framework.bundle"
        bundle.write_bytes(data)
        if f"{target} HEAD" not in git(root, "bundle", "list-heads", str(bundle)).splitlines():
            raise ValueError("代码包与目标提交不一致")
        if site is not None:
            config = site / "nightly.json"
            original = config.read_bytes()
            settings = site / "daily.env"
            original_env = settings.read_bytes() if add_case or site_plan else None
            replacement = validate_binding(root, target, bundle, config, model, add_case, changes, site_plan)
        git(root, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", str(bundle), "HEAD")
        git(root, "merge-base", "--is-ancestor", current, target)
        if (git(root, "rev-parse", "FETCH_HEAD") != target or git(root, "rev-parse", "HEAD") != current
                or git(root, "status", "--porcelain")):
            raise ValueError("更新期间站点状态变动，未切换")
        if site is None:
            git(root, "merge", "--ff-only", "--quiet", target)
        else:
            with tempfile.TemporaryDirectory(dir=site) as stage:
                changed = replacement is not None and replacement != original
                if changed:
                    candidate = Path(stage) / "nightly.json"
                    candidate.write_bytes(replacement)
                    attrs = config.stat()
                    if (attrs.st_uid, attrs.st_gid) != (os.geteuid(), os.getegid()):
                        os.chown(candidate, attrs.st_uid, attrs.st_gid)
                    candidate.chmod(stat.S_IMODE(attrs.st_mode))
                if original_env is not None and (settings.is_symlink() or settings.read_bytes() != original_env):
                    raise ValueError("升级期间 daily.env 已变动，未切换清单")
                if config.is_symlink() or config.read_bytes() != original:
                    raise ValueError("升级期间 nightly.json 已变动，未覆盖")
                if current != target:
                    git(root, "merge", "--ff-only", "--quiet", target)
                if changed:
                    candidate.replace(config)
                    detail = f"已追加 {add_case[0]}，保留已启用用例" if add_case else "已更新模型路径"
                    if site_plan:
                        detail = f"已按站点清单 {site_plan} 设置用例和顺序"
                    print(f"{config} {detail}，其他站点字段保持不变。", flush=True)
    if git(root, "rev-parse", "HEAD") != target:
        raise ValueError("更新后的提交号不匹配")


def main(argv=None):
    parser = argparse.ArgumentParser(description="昇腾 Docker 站点更新。切换前核对本机权重，默认不触发推理。", allow_abbrev=False)
    parser.add_argument("--verify-only", action="store_true", help="校验升级文件，不修改站点")
    parser.add_argument("--run", action="store_true", help="更新后手动启动同一正式服务，批次内完成预检")
    parser.add_argument("--notify", choices=("off",), help="仅显式指定 off 时关闭站点通知")
    parser.add_argument("--import-https-proxy", action="store_true")
    parser.add_argument("--insecure-downloads", action="store_true", help="仅限公开下载，固定清单摘要")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--pin-wheel", metavar="VERSION", help="安装后固定随包收录的 Wheel，仅用于联调")
    selection.add_argument("--follow-latest", action="store_true", help="取消固定 Wheel 并恢复证书校验")
    selection.add_argument("--nightly", action="store_true", help="按已安装站点的环境选取当天最新 Nightly")
    weights = parser.add_mutually_exclusive_group()
    weights.add_argument("--site-plan", metavar="NAME", help="应用部署包内的有序站点清单，保留已启用用例及已有绑定")
    weights.add_argument("--add-case", nargs=3, metavar=("ID", "IMAGE_ID", "MODEL_DIR"),
                         help="在本机按顺序追加一个用例，插件制品需预先配置固定 Release，指定成品镜像完整 ID 和模型绝对路径")
    weights.add_argument("--case-model", dest="by_case", action="append", metavar="ID=/path",
                         help="逐组指定宿主机模型目录，可重复指定不同用例编号")
    weights.add_argument("--model", help="核对并切换已启用用例的宿主机权重目录，保留原镜像与其他站点字段")
    parser.add_argument("--install-root", type=Path, help="首次安装时使用的框架绝对路径")
    args = parser.parse_args(argv)
    if args.model is not None and not Path(args.model).is_absolute():
        raise ValueError("--model 需要宿主机上的绝对目录")
    if args.by_case:
        seen = set()
        for item in args.by_case:
            name, _, path = item.partition("=")
            if not name or not Path(path).is_absolute() or name in seen:
                raise ValueError("--case-model 需要唯一的用例编号和绝对目录，例如 TC-02=/data/models/example")
            seen.add(name)
    if args.site_plan is not None and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", args.site_plan):
        raise ValueError("--site-plan 需要部署包中的清单名")
    if args.add_case:
        name, image, model = args.add_case
        if (not re.fullmatch(r"TC-[0-9]{2,6}", name) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image)
                or not PurePosixPath(model).is_absolute() or ".." in PurePosixPath(model).parts):
            raise ValueError("--add-case 需要用例编号、成品镜像完整 sha256 ID 和模型绝对目录")
    if args.verify_only and (args.run or args.notify or args.model or args.by_case or args.add_case or args.site_plan
                             or args.import_https_proxy or args.insecure_downloads
                             or args.pin_wheel is not None or args.follow_latest or args.nightly):
        raise ValueError("--verify-only 仅校验更新包，请单独使用")
    entry = Path(sys.argv[0]).resolve()
    unpacked = entry.name == "update_tc02.py" and Path(__file__).resolve() == entry
    pins, data = read_kit(entry.parent if unpacked else entry)
    if args.pin_wheel is not None and (not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+rc[0-9]+", args.pin_wheel)
            or args.pin_wheel not in pins.get("versions", [])):
        raise ValueError("更新包未收录此 Wheel，保留站点原状")
    if (args.follow_latest or args.nightly) and args.insecure_downloads:
        raise ValueError("--follow-latest 和 --nightly 不接受 --insecure-downloads")
    print("更新目标", pins["target"], flush=True)
    if args.verify_only:
        return 0
    if platform.system() != "Linux" or platform.machine() != "aarch64" or os.geteuid() != 0:
        raise ValueError("请在昇腾宿主机上以 root 运行")
    root = args.install_root or ROOT
    site = SITE
    marker = root / ".daily-deps/layout.json"
    if not root.is_absolute() or root.resolve() != root or marker.is_symlink() or marker.parent.is_symlink():
        raise ValueError("请使用原安装目录的真实绝对路径")
    if marker.exists():
        if not marker.is_file() or marker.stat().st_size > 4096:
            raise ValueError("请检查原安装路径文件")
        binding = json.loads(marker.read_bytes())
        if (not isinstance(binding, dict) or binding.get("root") != str(root)
                or not isinstance(binding.get("site"), str)):
            raise ValueError("请核对原安装路径")
        site = Path(binding["site"])
        if not site.is_absolute() or site.resolve() != site:
            raise ValueError("请核对原配置目录")
    elif root != ROOT:
        raise ValueError("非默认部署缺少 .daily-deps/layout.json")
    parser_zip = root / ".daily-deps/pyyaml.zip"
    if (site.is_symlink() or parser_zip.parent.is_symlink()
            or any(p.is_symlink() or not p.is_file() for p in (site / "nightly.json", site / "daily.env", parser_zip))
            or sha256(parser_zip.read_bytes()).hexdigest() != PARSER):
        raise ValueError("原站点文件或 YAML 依赖缺失、变更，请核对已有部署")
    state = subprocess.check_output(["systemctl", "show", "-p", "ActiveState", "--value",
                                     "kvclient-daily.service"], timeout=20, text=True).strip()
    if state not in {"inactive", "failed"}:
        raise ValueError("每日服务未空闲，本次未更新")
    if unpacked or args.add_case or args.site_plan:
        info = (site / "daily.env").stat()
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise ValueError("请先核对原站点 daily.env 的属主和权限，应为 root 所有且权限为 600")
        timer = subprocess.check_output(["systemctl", "show", "-p", "ActiveState", "--value",
                                         "kvclient-daily.timer"], timeout=20, text=True).strip()
        if timer not in {"inactive", "failed"}:
            raise ValueError("请在维护窗口手动停用正在等待的 kvclient-daily.timer，升级后按需恢复")
    options = []
    if args.notify:
        options += ["--notify", args.notify]
    if args.import_https_proxy:
        options.append("--import-https-proxy")
    if args.pin_wheel:
        options += ["--pin-wheel", args.pin_wheel]
    if args.follow_latest:
        options.append("--follow-latest")
    if args.nightly:
        options.append("--nightly")
    if args.insecure_downloads:
        if not pins.get("wheel"):
            raise ValueError("此更新包未提供可信 Wheel 清单摘要，需使用可信 CA")
        options.append("--insecure-downloads")
        if not args.pin_wheel:
            options += ["--wheel-manifest-sha256", pins["wheel"]]
        if pins.get("mooncake"):
            options += ["--mooncake-manifest-sha256", pins["mooncake"]]
    if unpacked or args.add_case or args.site_plan:
        # Keep the pre-upgrade revision and private site settings together, never in reports.
        previous = git(root, "rev-parse", "HEAD")
        if previous not in set(pins["bases"]) | {pins["target"]} or git(root, "status", "--porcelain"):
            raise ValueError("原站点有本地改动或版本未收录，已保留工作区")
        backup = Path(tempfile.mkdtemp(prefix=".before-upgrade-", dir=site))
        (backup / "revision").write_text(previous + "\n")
        for name in ("nightly.json", "daily.env"):
            shutil.copyfile(site / name, backup / name)
        print(f"UPGRADE_BACKUP={backup}", flush=True)
    upgrade(root, pins["target"], data, site=site, model=args.by_case or args.model,
            bases=pins["bases"], add_case=args.add_case, changes=options, site_plan=args.site_plan)
    print("代码和站点已核对，沿用固定镜像及服务单元。", flush=True)
    if args.add_case:
        print(f"CASE_ENABLED={args.add_case[0]} FRAMEWORK={pins['target']}", flush=True)
    if args.site_plan:
        print(f"SITE_PLAN={args.site_plan} FRAMEWORK={pins['target']}", flush=True)
    cli = ["bash", str(root / "deploy/daily/tc02.sh")]
    if options:
        subprocess.run([*cli, "settings", *options], check=True)
    if args.run:
        # The service performs its own preflight and resolves one immutable candidate per batch.
        return subprocess.run([*cli, "manual"]).returncode
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main())
    except (BadZipFile, KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"更新或执行未完成，{exc}")
