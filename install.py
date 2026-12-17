#!/usr/bin/env python3
"""Standalone, standard-library bootstrap for the immutable TC-02 A2 deployment kit.

Run this file on the host, not inside the inference container. The kit owns
image preparation, credential prompts, systemd installation and DSH preflight.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from http.client import HTTPException
import os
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

TAG = "tc02-a2-20261217.2"
COMMIT = "cf442094e17f4820e5e64265d1292e122316df43"
ARCHIVE = "tc02-a2.tar"
URL = f"https://github.com/xiaotangyuan528/inference-regression/releases/download/{TAG}/{ARCHIVE}"
SIZE = 236431360
SHA256 = "2a7f811359bf457ba9714e3753428f5c2420e46ea7a1d23e75ff2d52a21a9858"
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
            if isinstance(getattr(exc, "reason", exc), ssl.SSLCertVerificationError):
                raise ValueError("证书校验失败，请用 --ca-bundle 指定可信 CA 文件") from None
            if attempt == 3:
                code = getattr(exc, "code", type(exc).__name__)
                raise ValueError(f"下载失败（{code}），可将 {ARCHIVE} 与 install.py 放在一起重试") from None
            time.sleep(2 ** attempt)


def download(target, ca):
    ctx = ssl.create_default_context(cafile=ca or None)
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


def obtain(cache, source, ca):
    """Take a private copy before checking and executing, including for local transfers."""
    archive = cache / ARCHIVE
    if source is None:
        log(f"从 GitHub 下载 {TAG}，约 {SIZE // 1024 ** 2} MiB")
        download(archive, ca)
    else:
        if source.is_symlink() or not source.is_file() or source.stat().st_size != SIZE:
            raise ValueError(f"本地包不存在、类型或大小不正确，未覆盖 {source}")
        log(f"使用本地包 {source}")
        shutil.copyfile(source, archive)
    if archive.stat().st_size != SIZE or digest(archive) != SHA256:
        raise ValueError("部署包 SHA-256 或大小不匹配，已停止")
    log(f"部署包 SHA-256 校验通过 {SHA256}")
    return archive


def unpack(archive):
    """Extract only regular members of this pinned kit, including on Python 3.10."""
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


def check_host():
    if platform.system() != "Linux" or platform.machine() != "aarch64" or os.geteuid() != 0:
        raise ValueError("请在 A2 Linux ARM64 宿主机上以 root 运行。仅取包可用 --download-only")
    required = ("bash", "git", "docker", "systemctl", "systemd-run", "journalctl",
                "npu-smi", "sha256sum", "install", "tar", "/usr/bin/python3")
    missing = [tool for tool in required if not shutil.which(tool)]
    if missing:
        raise ValueError("宿主机缺少 " + ", ".join(missing))
    if not Path("/run/systemd/system").is_dir():
        raise ValueError("当前环境没有运行 systemd，请在宿主机执行")
    subprocess.run(["/usr/bin/python3", "-I", "-c",
                    "import sys; sys.exit(0 if sys.version_info >= (3,10) else '需要 Python 3.10+')"],
                   check=True)
    subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL, check=True, timeout=30)
    if any(p.is_symlink() for p in (ROOT, SITE, SITE / "daily.env", SITE / "nightly.json",
                                    SITE / "mooncake.json", ROOT / ".daily-deps")):
        raise ValueError("部署目录或配置为符号链接，请先核对")
    if ROOT.exists():
        def git(*args):
            return subprocess.check_output(["git", "-C", ROOT, *args], text=True).strip()
        if not (ROOT / ".git").is_dir() or git("rev-parse", "HEAD") != COMMIT or git("status", "--porcelain"):
            raise ValueError(f"{ROOT} 有其他版本或本地改动，已保留原目录。首次安装不会自动升级")
    if not (SITE / "nightly.json").exists():
        for name in ("kvclient-daily.service", "kvclient-daily.timer", "kvclient-master.service"):
            dest = UNITS / name
            src = ROOT / "deploy/daily" / name
            if dest.is_symlink() or (dest.exists() and (not src.is_file() or digest(src) != digest(dest))):
                raise ValueError(f"已有不同的服务文件，未覆盖 {dest}")
    if not sys.stdin.isatty() and not (SITE / "daily.env").is_file():
        raise ValueError("首次配置需要交互终端，请下载 install.py 后在终端执行")


def prepare(command):
    log("开始准备固定 Docker 镜像、站点配置和 DSH 预检。密钥只在本机输入。")
    if not (SITE / "nightly.json").exists():
        log("请准备本机已验证的 MiniMax-M2.7 FP8 权重目录和基础镜像名称或 ID。")
    env = os.environ.copy()
    for key in ("BASH_ENV", "ENV", "PYTHONPATH", "PYTHONHOME", "GITHUB_TOKEN", "GH_TOKEN",
                "UCM_BUILD_TOKEN_FILE", "UCM_DSH_API_KEY", "UCM_XIAOLUBAN_TOKEN"):
        env.pop(key, None)
    env.update(UCM_AUTO_BUILD="0", UCM_RC_PUBLISH="0")
    rc = subprocess.run(["bash", *command], env=env).returncode
    if rc:
        log("安装或预检未通过。请查看上方失败阶段，已有配置和报告已保留。")
        if (SITE / "nightly.json").is_file():
            log("若提示 release-build-required，请先补齐对应源码的候选包，再运行同一入口复检。")
        return rc if rc > 0 else 2
    log("TC-02 安装和预检通过。未触发推理、演练通知或启用定时器。")
    log("验收入口 /opt/inference-regression/deploy/daily/tc02.sh")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="首次部署 TC-02 固定 Docker 环境并预检 DSH 配置")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--download-only", action="store_true", help="仅取包和校验，生成可转移目录")
    mode.add_argument("--verify-only", action="store_true", help="仅校验本地部署包，不联网")
    parser.add_argument("--archive", type=Path, help="指定本地 tc02-a2.tar，默认查找当前目录和脚本目录")
    parser.add_argument("--ca-bundle", type=Path, help="下载用的可信 CA，默认读取 UCM_CA_BUNDLE")
    args = parser.parse_args(argv)
    source = local_archive(args.archive)
    if args.verify_only and source is None:
        raise ValueError("未找到本地包，请将 tc02-a2.tar 与脚本放在一起或指定 --archive")
    deploying = not (args.download_only or args.verify_only)
    if deploying:
        check_host()
        parser_zip = ROOT / ".daily-deps/pyyaml.zip"
        if parser_zip.is_symlink():
            raise ValueError("请核对已安装的 YAML 依赖，拒绝符号链接")
        if (source is None and (SITE / "nightly.json").is_file()
                and parser_zip.is_file() and digest(parser_zip) == PARSER_SHA256):
            log("发现同版站点，复用已有配置和镜像。")
            return prepare([ROOT / "deploy/daily/tc02.sh", "prepare"])
    ca = args.ca_bundle or os.getenv("UCM_CA_BUNDLE")
    with tempfile.TemporaryDirectory(prefix=".tc02-", dir=Path.cwd() if args.download_only else None) as name:
        archive = obtain(Path(name), source, ca)
        kit = unpack(archive)
        if args.download_only:
            dest = Path(tempfile.mkdtemp(prefix="tc02-a2.", dir=Path.cwd()))
            shutil.copyfile(Path(__file__).resolve(), dest / "install.py")
            archive.rename(dest / ARCHIVE)
            (dest / (ARCHIVE + ".sha256")).write_bytes(f"{SHA256}  {ARCHIVE}\n".encode("ascii"))
            log(f"请将整个目录传到 A2，在目录中运行 python3 install.py。目录为 {dest}")
        elif deploying:
            return prepare([kit / "install-tc02.sh"])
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
