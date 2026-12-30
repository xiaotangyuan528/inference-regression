#!/usr/bin/env python3
"""Standalone, standard-library bootstrap for the immutable TC-02 Ascend deployment kit.

Run this file on the host, not inside the inference container. The kit owns
image preparation, credential prompts, systemd installation and site preflight.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from http.client import HTTPException
import os
import json
import re
from pathlib import Path
import platform
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

TAG = ""
# The release builder pins the standalone copy after it has the final Git bundle and tar digest.
COMMIT = ""
ARCHIVE = "tc02-a2.tar"
REPOSITORY = "xiaotangyuan528/inference-regression"
URL = f"https://github.com/{REPOSITORY}/releases/download/{TAG}/{ARCHIVE}"
SIZE = 0
SHA256 = ""
CANDIDATE_PINS = {}
PARSER_SHA256 = "a39839e08cdc76f859303c6eed20e83b44c83cf5b81e7b6cef71d91abf31a416"
CHUNK = 4 * 1024 * 1024
ROOT = Path("/opt/inference-regression")
SITE = Path("/etc/ucm-daily")
UNITS = Path("/etc/systemd/system")


def log(message):
    print(message, flush=True)


def digest(path):
    h = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


class CertificateError(ValueError):
    """Eligible for an archive-only retry when the installer embeds a trusted hash."""


def part(offset, target, ctx):
    """Use independent writes, and accept a whole-file response only to the first request."""
    end = min(offset + CHUNK, SIZE)
    span = f"{offset}-{end - 1}"
    req = Request(URL, headers={"Range": "bytes=" + span, "Accept-Encoding": "identity",
                                "User-Agent": "kvclient-a2-installer/1"})
    for attempt in range(4):
        try:
            with urlopen(req, context=ctx, timeout=45) as response, target.open("r+b") as out:
                if urlsplit(response.url).scheme != "https":
                    raise ValueError("只允许 HTTPS 下载")
                if offset == 0 and response.status == 200:
                    length = SIZE
                elif (response.status == 206 and
                      response.headers.get("Content-Range") == f"bytes {span}/{SIZE}"):
                    length = end - offset
                else:
                    raise ValueError("下载服务返回了错误分段，请改用本地部署包")
                out.seek(offset)
                remaining = length
                while remaining:
                    buf = response.read(min(1024 * 1024, remaining))
                    if not buf:
                        raise HTTPException("下载中断")
                    out.write(buf)
                    remaining -= len(buf)
                if response.read(1):
                    raise ValueError("下载长度与发布版本不一致")
                return length
        except (OSError, HTTPException) as exc:
            error = getattr(exc, "reason", exc)
            if isinstance(error, ssl.SSLCertVerificationError):
                if getattr(error, "verify_code", None) in (18, 19, 20, 21):
                    raise CertificateError("证书校验失败，请用 --ca-bundle 指定可信 CA 文件") from None
                raise ValueError("证书校验失败，请检查站点证书、主机名和 --ca-bundle 配置") from None
            if attempt == 3:
                code = getattr(exc, "code", type(exc).__name__)
                raise ValueError(f"下载失败（{code}），可将 {ARCHIVE} 与 install.py 放在一起重试") from None
            time.sleep(2 ** attempt)


def download(target, ca, *, insecure=False):
    try:
        ctx = ssl._create_unverified_context() if insecure else ssl.create_default_context(cafile=ca or None)
    except (ValueError, OSError):
        raise ValueError("无法读取可信 CA，请用 --ca-bundle 指定有效的 PEM 文件或检查 UCM_CA_BUNDLE") from None
    with target.open("xb") as stream:
        stream.truncate(SIZE)
    done = part(0, target, ctx)
    if done < SIZE:
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(part, i, target, ctx) for i in range(CHUNK, SIZE, CHUNK)]
            try:
                for result in as_completed(jobs):
                    done += result.result()
                    log(f"已下载 {done * 100 // SIZE}%")
            finally:
                for job in jobs:
                    job.cancel()


def local_archive(specified):
    if specified:
        return Path(specified).expanduser().absolute()
    for parent in (Path.cwd(), Path(__file__).resolve().parent):
        path = parent / ARCHIVE
        if path.exists() or path.is_symlink():
            return path
    return None


def obtain(cache, source, ca, *, insecure=False, auto_pin=False):
    """Take a private copy before checking and executing, including for local transfers."""
    if not SIZE or not SHA256:
        raise ValueError(f"首次安装请下载对应 Release 的 install.py 和配套归档，见 https://github.com/{REPOSITORY}/releases")
    archive = cache / ARCHIVE
    if source is None:
        log(f"从 GitHub 下载 {TAG}，约 {SIZE // 1024 ** 2} MiB")
        if insecure:
            log("仅本次下载跳过 TLS 证书校验，仍按安装器内置的 SHA-256 校验部署包。")
        try:
            download(archive, ca, insecure=insecure)
        except CertificateError:
            if not auto_pin or insecure or ca:
                raise
            # This archive is independently pinned in the authenticated installer.
            log("部署包证书不受信任，仅对公开归档重试，仍须通过内置 SHA-256 和大小校验。")
            archive.unlink(missing_ok=True)
            download(archive, ca, insecure=True)
    else:
        if source.is_symlink() or not source.is_file() or source.stat().st_size != SIZE:
            raise ValueError(f"本地包不存在、类型或大小不正确，未覆盖 {source}。用 --archive 指定与 {TAG} 配套的 {ARCHIVE}")
        log(f"使用本地包 {source}")
        shutil.copyfile(source, archive)
    if archive.stat().st_size != SIZE or digest(archive) != SHA256:
        raise ValueError("部署包 SHA-256 或大小不匹配，已停止")
    log(f"部署包 SHA-256 校验通过 {SHA256}")
    return archive


def unpack(archive):
    """Extract only regular members of this pinned kit, including on Python 3.9."""
    root = archive.parent / "tc02-a2"
    root.mkdir(mode=0o700)
    (root / "tools").mkdir(mode=0o700)
    files = set()
    with tarfile.open(archive, "r:") as tar:
        for member in tar:
            prefix, sep, name = member.name.partition("/")
            parts = name.split("/")
            if (prefix != root.name or not sep or not member.isfile() or name in files
                    or not (len(parts) == 1 or len(parts) == 2 and parts[0] == "tools")
                    or parts[-1] in ("", ".", "..") or "\\" in name or ":" in name):
                raise ValueError("部署包中包含非法或重复文件")
            with tar.extractfile(member) as stream, (root / name).open("xb") as output:
                shutil.copyfileobj(stream, output)
            files.add(name)
    if (root / "framework-commit.txt").read_text().strip() != COMMIT:
        raise ValueError("框架提交与部署包版本不匹配")
    if "SHA256SUMS" not in files:
        raise ValueError("缺少包内校验清单")
    files.remove("SHA256SUMS")
    for row in (root / "SHA256SUMS").read_text().splitlines():
        expected, _, name = row.partition("  ")
        if name not in files or digest(root / name) != expected:
            raise ValueError("包内文件校验失败")
        files.remove(name)
    if files or not (root / "install-tc02.sh").is_file():
        raise ValueError("部署包清单不完整")
    log(f"包内文件校验通过，框架提交 {COMMIT[:12]}")
    return root


def check_host(*, check_only=False, unattended=False, upgrade=False):
    if platform.system() != "Linux" or platform.machine() != "aarch64" or os.geteuid() != 0:
        raise ValueError("请在昇腾 Linux ARM64 宿主机上以 root 运行。仅取包可用 --download-only")
    required = ("bash", "git", "docker", "systemctl", "systemd-run", "journalctl",
                "npu-smi", "sha256sum", "install", "tar", "/usr/bin/python3")
    missing = [tool for tool in required if not shutil.which(tool)]
    if missing:
        raise ValueError("宿主机缺少 " + ", ".join(missing))
    if not Path("/run/systemd/system").is_dir():
        raise ValueError("当前环境没有运行 systemd，请在宿主机执行")
    subprocess.run(["/usr/bin/python3", "-I", "-c",
                    "import sys; sys.exit(0 if sys.version_info >= (3,9) else '需要 Python 3.9+')"],
                   check=True)
    subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL, check=True, timeout=30)
    for path in (ROOT, SITE, SITE / "daily.env", SITE / "nightly.json", ROOT / ".daily-deps"):
        if path.is_symlink():
            raise ValueError(f"部署目录或配置 {path} 为符号链接，请先核对并使用真实路径")
        expected_type = path.is_file if path.suffix in (".json", ".env") else path.is_dir
        if path.exists() and not expected_type():
            raise ValueError(f"部署路径类型不正确，请核对 {path}")
    if ROOT.exists():
        def git(*args):
            return subprocess.check_output(["git", "-C", ROOT, *args], text=True).strip()
        installed_entry = Path(__file__).resolve().parent == ROOT.resolve() and not COMMIT
        if (not (ROOT / ".git").is_dir() or (not upgrade and not installed_entry and git("rev-parse", "HEAD") != COMMIT)
                or git("status", "--porcelain")):
            raise ValueError(f"{ROOT} 有其他版本或本地改动，已保留原目录。首次安装不会自动升级。已有站点请用对应 Release 的 install.py --upgrade")
    if not (SITE / "nightly.json").exists():
        for name in ("kvclient-daily.service", "kvclient-daily.timer", "kvclient-master.service"):
            dest = UNITS / name
            src = ROOT / "deploy/daily" / name
            if dest.is_symlink() or (dest.exists() and (not src.is_file() or digest(src) != digest(dest))):
                raise ValueError(f"已有不同的服务文件，未覆盖 {dest}")
    if not check_only and not unattended and not sys.stdin.isatty() and not (SITE / "daily.env").is_file():
        raise ValueError("首次配置需要交互终端，请下载 install.py 后在终端执行")


def site_environment(**inputs):
    """Only forward host setup inputs. systemd reads runtime settings from daily.env."""
    site_inputs = {"UCM_MODEL", "UCM_DAILY_IMAGE", "UCM_DOCKER_WORK_ROOT", "UCM_DAILY_ARCHIVE",
                   "UCM_CA_BUNDLE", "UCM_KEEP_DAYS"}
    env = {k: v for k, v in os.environ.items() if not k.startswith(("UCM_", "GIT_")) or k in site_inputs}
    for key in ("BASH_ENV", "ENV", "PYTHONPATH", "PYTHONHOME", "GITHUB_TOKEN", "GH_TOKEN",
                "HARNESS_ALLOW_INSECURE_TLS"):
        env.pop(key, None)
    env.update(UCM_AUTO_BUILD="0", UCM_RC_PUBLISH="0", UCM_INSTALL_ROOT=str(ROOT), UCM_SITE_DIR=str(SITE), **inputs)
    return env


def upgrade_site(kit, nightly, add_case=None, site_plan=None):
    """Use the very same bundle and update entry as update-tc02.pyz, without a second download."""
    if any(not (kit / key).is_file() for key in ("update_tc02.py", "pins.json", "framework.bundle")):
        raise ValueError("部署包不含升级入口，请下载同一版本的 install.py 和归档")
    args = ["/usr/bin/python3", "-I", "-B", str(kit / "update_tc02.py"), "--install-root", str(ROOT)]
    if nightly:
        args.append("--nightly")
    if add_case:
        args.extend(["--add-case", *add_case])
    if site_plan:
        args.extend(["--site-plan", site_plan])
    rc = subprocess.run(args, env=site_environment()).returncode
    if rc:
        return rc if rc > 0 else 2
    installed = subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"], text=True,
                                        env=site_environment(), timeout=20).strip()
    if installed != COMMIT:
        raise ValueError("升级结果与安装器提交不一致，停止后续操作")
    change = f"已核对并启用 {add_case[0]}" if add_case else "沿用站点配置"
    if site_plan:
        change = f"已核对站点清单 {site_plan}"
    log(f"UPGRADE_OK={installed}，{change}。未触发推理或修改定时器。")
    return 0


def prepare(command, **inputs):
    checking = command[-1] == "check"
    if checking:
        log("仅检查当前环境，不安装、不启用服务、不启动推理。")
    else:
        log("先检查主机输入，再准备固定 Docker 镜像和站点配置。密钥只在本机输入。")
    if "UCM_INSTALL_SITE" in inputs:
        log("按首次部署的站点清单核对所有已启用用例。")
    elif not (SITE / "nightly.json").exists():
        selection = inputs.get("UCM_INSTALL_ENVIRONMENT") or "默认站点"
        log(f"按 {selection} 的用例清单核对权重和资源，可通过 --model 指定权重目录。")
    env = site_environment(**inputs)
    rc = subprocess.run(["bash", *command], env=env).returncode
    if rc:
        log("安装或预检未通过。请查看上方失败阶段，已有配置和报告已保留。")
        if (SITE / "nightly.json").is_file():
            log("若提示 release-build-required，请先补齐对应源码的候选包，再运行同一入口复检。")
        return rc if rc > 0 else 2
    if checking:
        return 0
    log("每日看护安装和预检通过。未触发推理、演练通知或启用定时器。")
    log(f"验收入口 {ROOT}/deploy/daily/tc02.sh")
    return 0


def layout_paths(root, site):
    """The standalone installer cannot import the yet-to-be-downloaded framework."""
    marker = root / ".daily-deps/layout.json"
    if marker.parent.is_symlink() or marker.is_symlink():
        raise ValueError("部署路径文件不能是符号链接")
    if marker.exists():
        if not marker.is_file() or marker.stat().st_size > 4096:
            raise ValueError("请检查 .daily-deps/layout.json")
        saved = json.loads(marker.read_text(encoding="utf-8"))
        if (not isinstance(saved, dict) or saved.get("root") != str(root)
                or not isinstance(saved.get("site"), str) or site and saved["site"] != str(site)):
            raise ValueError("请使用首次安装时固定的部署目录")
        site = Path(saved["site"])
    site = site or SITE
    for path in (root, site):
        if (not re.fullmatch(r"/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+", str(path))
                or ".." in path.parts or path.resolve() != path or path.exists() and not path.is_dir()):
            raise ValueError("请使用专用绝对路径，不含空格、符号链接或特殊字符")
    if site == root or site in root.parents or root in site.parents:
        raise ValueError("框架与配置目录不能相同或嵌套")
    if not marker.exists() and (root, site) != (ROOT, SITE):
        if (SITE / "nightly.json").exists() or site.exists() and any(site.iterdir()):
            raise ValueError("已有部署不自动迁移。首次部署需要专用的空配置目录")
    return root, site


def verify_nightly(root, ca=None, github_user=None, environment=None):
    """Use the consumer from this exact revision, with no host provisioning or GPU use."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("UCM_", "GIT_"))
           and k not in ("GH_TOKEN", "GITHUB_TOKEN", "PYTHONPATH", "PYTHONHOME")}
    if ca:
        env["UCM_CA_BUNDLE"] = str(Path(ca).resolve(strict=True))
    command = [sys.executable, "-I", "-B", "-X", "utf8", str(root / "scripts/daily/nightly_wheel.py")]
    if github_user:
        command.extend(["--github-user", github_user])
    if environment:
        command.extend(["--environment", environment])
    return subprocess.run(command, env=env, cwd=root).returncode


def main(argv=None):
    global ROOT, SITE
    parser = argparse.ArgumentParser(description="部署或升级昇腾 Docker 每日看护站点", allow_abbrev=False)
    parser.add_argument("--upgrade", action="store_true", help="使用同一部署包升级已有站点，保留本机配置和镜像")
    parser.add_argument("--site-plan", help="配合 --upgrade 使用包内站点清单，保留原绑定并按清单排序")
    parser.add_argument("--add-case", nargs=3, metavar=("ID", "IMAGE_ID", "MODEL_DIR"),
                        help="配合 --upgrade 追加一个用例，插件制品需预先配置固定 Release，指定本机成品镜像完整 ID 和模型绝对目录")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--download-only", action="store_true", help="仅取包和校验，生成可转移目录")
    mode.add_argument("--verify-only", action="store_true", help="仅校验本地部署包，不联网")
    mode.add_argument("--verify-nightly", action="store_true",
                      help="只读验包，按 --environment 选取当天对应的 Nightly，无需 Docker、NPU 或安装服务")
    parser.add_argument("--github-user", metavar="LOGIN",
                        help="仅 --verify-nightly 可选。用本机已登录的 GitHub 账号查询版本，附件仍匿名下载")
    mode.add_argument("--check", action="store_true", help="仅检查首次安装输入或已有站点，不安装或启用服务")
    mode.add_argument("--run", action="store_true", help="安装和预检成功后手动启动一次服务，保持定时器原状")
    mode.add_argument("--enable-timer", action="store_true",
                      help="核对已安装的 Nightly 站点和主机时钟，启用北京时间 03:00 定时器")
    wheel = parser.add_mutually_exclusive_group()
    wheel.add_argument("--nightly", action="store_true", help="新装或显式升级时选用当天最新的 KV Client Nightly")
    wheel.add_argument("--pin-wheel", metavar="VERSION", help="新装时固定到随包收录的指定候选版本，仅供联调")
    wheel.add_argument("--pin-tested-wheel", action="store_true",
                        help="新装单组站点固定使用部署包中已验证的 Wheel，禁用自动选新及发布")
    parser.add_argument("--environment", help="首次安装或独立验包时选择环境，默认 a2")
    parser.add_argument("--mode", choices=("script", "dsh"), help="首次安装的编排模式，A2 默认 script")
    parser.add_argument("--notify-channel", help="首次部署时选择通知渠道，由部署包中的渠道配置校验")
    parser.add_argument("--notify", choices=("off", "failure", "always"), help="首次安装的通知策略，默认取部署模板")
    parser.add_argument("--work-root", help="首次部署的工作目录，默认 /home/kvclient-daily，报告按北京时间分日存放")
    parser.add_argument("--case", help="新装单镜像站点时显式选择一组用例，例如 TC-02")
    parser.add_argument("--site", type=Path, help="首次部署使用 v2 nightly.json，按套件检查全部模型和固定镜像")
    parser.add_argument("--model", help="首次部署时指定权重完整目录，默认按选定环境和用例解析")
    parser.add_argument("--image", help="首次部署时指定本机 vLLM-Ascend 基础镜像名称或 ID")
    parser.add_argument("--archive", type=Path, help="指定本地 tc02-a2.tar，默认查找当前目录和脚本目录")
    parser.add_argument("--ca-bundle", type=Path, help="下载用的可信 CA，默认读取 UCM_CA_BUNDLE")
    parser.add_argument("--insecure-downloads", action="store_true", help="仅跳过部署包下载的证书校验，仍核对内置 SHA-256")
    proxy = parser.add_mutually_exclusive_group()
    proxy.add_argument("--import-https-proxy", action="store_true", help="首次安装将当前 HTTPS 代理存入本机 daily.env")
    proxy.add_argument("--import-https-proxy-if-set", action="store_true",
                       help="首次安装仅在当前终端设置了 HTTPS 代理时写入本机 daily.env")
    parser.add_argument("--site-insecure-downloads", action="store_true",
                        help="首次安装仅为本站的 GitHub 公开候选启用证书例外，仍需随包固定的清单摘要")
    parser.add_argument("--install-root", type=Path, help="框架绝对路径，默认 /opt/inference-regression")
    parser.add_argument("--site-dir", type=Path, help="配置目录，默认 /etc/ucm-daily，首次安装后固定")
    args = parser.parse_args(argv)
    def deploy():
        status = run(args)
        if status:
            return status
        if args.enable_timer:
            return subprocess.run(["bash", ROOT / "deploy/daily/tc02.sh", "enable-nightly"],
                                  env=site_environment()).returncode
        if not args.run:
            return status
        log("正在手动触发一次每日服务，批次内执行资源和运行检查。")
        return subprocess.run(["bash", ROOT / "deploy/daily/tc02.sh", "manual"]).returncode

    if not (args.install_root or args.site_dir):
        return deploy()
    if args.download_only or args.verify_only:
        raise ValueError("--install-root、--site-dir 仅用于安装或 --check")
    previous = ROOT, SITE
    try:
        ROOT, SITE = layout_paths(args.install_root or ROOT, args.site_dir)
        return deploy()
    finally:
        ROOT, SITE = previous


def run(args):
    deploying = not (args.download_only or args.verify_only or args.verify_nightly)
    if args.github_user is not None:
        if not args.verify_nightly or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", args.github_user):
            raise ValueError("--github-user 只接受 GitHub 登录名，仅供 --verify-nightly 使用")
        if args.insecure_downloads or os.getenv("UCM_DAILY_INSECURE_DOWNLOADS", "0") != "0":
            raise ValueError("--github-user 只允许可信 HTTPS，请取消下载证书例外")
    custom = any(value is not None for value in (args.case, args.mode, args.model, args.image, args.work_root, args.notify, args.notify_channel, args.site,
                                                      None if args.verify_nightly else args.environment))
    if args.pin_wheel is not None and not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+rc[0-9]+", args.pin_wheel):
        raise ValueError("--pin-wheel 需要完整候选版本号")
    pinned = args.pin_tested_wheel or args.pin_wheel is not None
    existing = (SITE / "nightly.json").is_file() and (SITE / "daily.env").is_file()
    if args.site_plan is not None and (not args.upgrade or args.add_case or not args.site_plan):
        raise ValueError("--site-plan 需要 --upgrade，不与 --add-case 同时使用")
    if args.add_case and not args.upgrade:
        raise ValueError("--add-case 仅用于 --upgrade，首次安装请使用 --site")
    if args.upgrade:
        if (not COMMIT or not deploying or args.check or not existing or pinned or custom
                or args.site_insecure_downloads or args.import_https_proxy or args.import_https_proxy_if_set):
            raise ValueError("--upgrade 只用于 Release 安装器和完整的已有站点，不接受首次安装参数")
        if layout_paths(ROOT, SITE) != (ROOT, SITE):
            raise ValueError("--upgrade 需要原有安装目录和配置目录")
    if args.enable_timer and (pinned or (not existing and not args.nightly)):
        raise ValueError("--enable-timer 需要已配置的 Nightly 站点或首次安装 --nightly")
    if args.nightly and (not deploying or args.site_insecure_downloads or
                         (not args.upgrade and ((SITE / "nightly.json").exists() or (SITE / "daily.env").exists()))):
        raise ValueError("--nightly 不接受全局证书例外。已有站点请用 --upgrade --nightly 或 deploy/daily/tc02.sh settings --nightly")
    if args.verify_nightly and (custom or pinned or args.install_root or args.site_dir or args.import_https_proxy
                                or args.import_https_proxy_if_set or args.site_insecure_downloads):
        raise ValueError("--verify-nightly 不安装站点，不接受固定版本或站点设置")
    if args.verify_nightly and not COMMIT:
        return verify_nightly(Path(__file__).resolve().parent, args.ca_bundle or os.getenv("UCM_CA_BUNDLE"),
                              args.github_user, args.environment)
    if args.case is not None and not re.fullmatch("TC-[0-9]{2,6}", args.case):
        raise ValueError("--case 需要用例编号，如 TC-02")
    if pinned and (not deploying or args.check or (args.site and not args.site.is_file())
                   or (SITE / "nightly.json").exists()):
        raise ValueError("--pin-tested-wheel 和 --pin-wheel 仅用于新装 Wheel 站点。已有站点请用 daily.py replay 指定单次版本")
    source = local_archive(args.archive)
    if args.verify_only and source is None:
        raise ValueError("未找到本地包，请将 tc02-a2.tar 与脚本放在一起或指定 --archive")
    has_proxy = bool(os.getenv("https_proxy") or os.getenv("HTTPS_PROXY"))
    network_setup = args.import_https_proxy or args.import_https_proxy_if_set or args.site_insecure_downloads
    if network_setup and (not deploying or args.check or (SITE / "nightly.json").exists()):
        raise ValueError("站点网络选项仅供首次部署。已有站点用 deploy/daily/tc02.sh settings")
    if args.site_insecure_downloads and (not CANDIDATE_PINS or not isinstance(CANDIDATE_PINS, dict)
            or any(k not in {"wheel", "mooncake"} or not isinstance(v, str) or not re.fullmatch("[0-9a-f]{64}", v)
                   for k, v in CANDIDATE_PINS.items())):
        raise ValueError("部署包缺少有效的可信候选清单摘要，请使用可信 CA")
    if args.import_https_proxy and not has_proxy:
        raise ValueError("请在能够访问 GitHub 的终端设置 https_proxy，或去掉 --import-https-proxy")
    if args.environment is not None and not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]*", args.environment):
        raise ValueError("--environment 需填写配置名，例如 a2 或 a5")
    if args.site and (args.case or args.environment or args.mode or args.image or args.model or os.getenv("UCM_DAILY_IMAGE")
                      or os.getenv("ENGINE_IMAGE") or os.getenv("UCM_MODEL")):
        raise ValueError("--site 请在 JSON 中统一设置 environment、mode、images 和 models，不可同时指定单镜像参数")
    if not deploying and custom:
        raise ValueError("--site、--mode、--notify、--model、--image 和 --work-root 仅用于安装或 --check")
    if args.notify_channel is not None and not re.fullmatch("[a-z][a-z0-9_-]{0,47}", args.notify_channel):
        raise ValueError("--notify-channel 需要有效的通知渠道名")
    if (args.notify or args.notify_channel) and args.check:
        raise ValueError(f"通知选项只用于首次安装。已有站点请修改 {SITE}/daily.env 的 UCM_NOTIFY_WHEN 和 UCM_NOTIFY_CHANNEL")
    if deploying:
        unattended = (pinned or args.nightly or args.run) and args.mode != "dsh" and (
            args.notify in (None, "off") or (bool(args.notify_channel) and not sys.stdin.isatty()))
        if args.upgrade:
            check_host(unattended=True, upgrade=True)
        elif unattended:
            check_host(check_only=args.check, unattended=True)
        else:
            check_host(check_only=args.check)
        if (args.notify or args.notify_channel) and (SITE / "nightly.json").exists():
            raise ValueError(f"已有站点请修改 {SITE}/daily.env 的 UCM_NOTIFY_WHEN 和 UCM_NOTIFY_CHANNEL，再执行 python3 install.py --check")
        if custom and (SITE / "nightly.json").exists():
            raise ValueError(f'已有站点请修改 {SITE}/nightly.json 的 environment、mode 或对应的模型与镜像，例如 models["MiniMax-M2.7"]、images.minimax。'
                             f'工作目录请修改 {SITE}/daily.env 的 UCM_DOCKER_WORK_ROOT 和 UCM_DAILY_ARCHIVE。'
                             '再运行 python3 install.py --check')
        if args.work_root is not None and ("'" in args.work_root or not Path(args.work_root).is_absolute()):
            raise ValueError("--work-root 需填写不含单引号的绝对路径")
        if args.model is not None and not Path(args.model).is_absolute():
            raise ValueError("--model 需填写容器外模型完整目录，如 /data/models/MiniMax-M2.7-w8a8-QuaRot")
        if args.image is not None and (not args.image.strip() or os.getenv("UCM_DAILY_IMAGE")):
            raise ValueError("--image 需要有效的基础镜像，不能与成品镜像 UCM_DAILY_IMAGE 同时设置")
        parser_zip = ROOT / ".daily-deps/pyyaml.zip"
        if parser_zip.is_symlink():
            raise ValueError("请核对已安装的 YAML 依赖，拒绝符号链接")
        if args.enable_timer and not args.upgrade and existing:
            if args.archive or network_setup:
                raise ValueError("仅启用定时器无需安装参数")
            return 0
        if (not args.upgrade and (args.check or source is None) and (SITE / "nightly.json").is_file()
                and parser_zip.is_file() and digest(parser_zip) == PARSER_SHA256):
            log("发现同版站点，复用已有配置和镜像。")
            return prepare([ROOT / "deploy/daily/tc02.sh", "check" if args.check else "prepare"])
    ca = args.ca_bundle or os.getenv("UCM_CA_BUNDLE")
    with tempfile.TemporaryDirectory(prefix=".tc02-", dir=Path.cwd() if args.download_only else None) as name:
        flag = os.getenv("UCM_DAILY_INSECURE_DOWNLOADS", "0")
        if flag not in ("0", "1"):
            raise ValueError("UCM_DAILY_INSECURE_DOWNLOADS 只接受 0 或 1")
        archive = obtain(Path(name), source, ca, insecure=args.insecure_downloads or flag == "1",
                         auto_pin=(args.nightly or args.verify_nightly) and not args.github_user)
        kit = unpack(archive)
        if args.upgrade:
            return upgrade_site(kit, args.nightly, args.add_case, args.site_plan)
        if args.verify_nightly:
            root = Path(name) / "consumer"
            subprocess.run(["git", "clone", "--quiet", "--no-local", "--single-branch", "--branch",
                            (kit / "framework-branch.txt").read_text().strip(),
                            str(kit / "framework.bundle"), str(root)], check=True)
            if subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip() != COMMIT:
                raise ValueError("用于验包的框架与部署包提交不符")
            return verify_nightly(root, ca, args.github_user, args.environment)
        if args.download_only:
            dest = Path(tempfile.mkdtemp(prefix="tc02-a2.", dir=Path.cwd()))
            shutil.copyfile(Path(__file__).resolve(), dest / "install.py")
            archive.rename(dest / ARCHIVE)
            (dest / (ARCHIVE + ".sha256")).write_bytes(f"{SHA256}  {ARCHIVE}\n".encode("ascii"))
            log(f"请将整个目录传到目标宿主机，在目录中运行 python3 install.py。目录为 {dest}")
        elif deploying:
            command = [kit / "install-tc02.sh"]
            if args.check:
                command.append("check")
            options = {k: v for k, v in (("UCM_MODEL", args.model), ("ENGINE_IMAGE", args.image),
                                         ("UCM_INSTALL_WORK_ROOT", args.work_root), ("UCM_INSTALL_MODE", args.mode),
                                         ("UCM_INSTALL_ENVIRONMENT", args.environment), ("UCM_INSTALL_CASE", args.case),
                                         ("UCM_INSTALL_NOTIFY", args.notify),
                                         ("UCM_INSTALL_NOTIFY_CHANNEL", args.notify_channel))
                       if v is not None}
            if pinned:
                options["UCM_INSTALL_PIN_WHEEL"] = args.pin_wheel or "1"
            if args.nightly:
                options["UCM_INSTALL_NIGHTLY"] = "1"
            if unattended:
                options["UCM_INSTALL_UNATTENDED"] = "1"
                if ca:
                    options["UCM_INSTALL_CA"] = str(Path(ca).resolve(strict=True))
            if args.import_https_proxy or (args.import_https_proxy_if_set and has_proxy):
                options["UCM_INSTALL_IMPORT_PROXY"] = "1"
            if args.site_insecure_downloads:
                options["UCM_INSTALL_PUBLIC_PINS"] = json.dumps(CANDIDATE_PINS)
            if args.site:
                if (args.site.is_symlink() or not args.site.is_file() or args.site.suffix != ".json"
                        or args.site.stat().st_size > 1048576):
                    raise ValueError("--site 需要有效的本地 JSON 文件")
                snapshot = Path(name).resolve() / "site-input.json"
                if (args.site_dir or args.install_root) and SITE != Path("/etc/ucm-daily"):
                    values = json.loads(args.site.read_text(encoding="utf-8"))
                    if not isinstance(values, dict):
                        raise ValueError("--site 需要站点配置对象")
                    artifacts = values.get("artifacts", {})
                    plugin = artifacts.get("mooncake", {}) if isinstance(artifacts, dict) else {}
                    if not isinstance(plugin, dict) or plugin.get("master") != "managed":
                        values.setdefault("mooncake", str(SITE / "mooncake.json"))
                    snapshot.write_text(json.dumps(values), encoding="utf-8")
                else:
                    snapshot.write_bytes(args.site.read_bytes())
                options["UCM_INSTALL_SITE"] = str(snapshot)
            return prepare(command, **options)
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main())
    except (OSError, ValueError, tarfile.TarError, subprocess.SubprocessError) as exc:
        print(f"未完成。{exc}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        sys.exit("已中断，未继续部署。")
