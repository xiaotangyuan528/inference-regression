"""Fetch an explicitly pinned public base via the trial host's HTTPS proxy."""
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import time
import ssl
import urllib.error
import urllib.request

REGISTRY = "quay.io/ascend/vllm-ascend"
ROOT = "https://quay.io/v2/ascend/vllm-ascend"
SWR_HOST = "swr.cn-southwest-2.myhuaweicloud.com"
SWR_REPO = "base_image/dockerhub/lmsysorg/sglang"
SWR_REGISTRY = SWR_HOST + "/" + SWR_REPO
SWR_ROOT = "https://" + SWR_HOST + "/v2/" + SWR_REPO
MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"
# DNS, connect, short reads, timeouts, TLS handshakes and broken HTTP streams.
TRANSIENT = {5, 6, 7, 18, 28, 35, 52, 55, 56, 92}
MAX_ATTEMPTS = 12
# With -L, some curl versions also enforce --max-filesize on redirect bodies.
# A Quay redirect can be larger than a tiny layer. matches() still requires
# the exact size and digest from the pinned manifest before promoting a blob.
MIN_BLOB_TRANSFER_LIMIT = 64 * 1024


def matches(path, sha, size):
    if not path.is_file() or (size is not None and path.stat().st_size != size):
        return False
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 << 20), b""):
            digest.update(block)
    return digest.hexdigest() == sha


def transfer(cmd, url, part, size, ca):
    """Resume from the actual file size after a disconnect, including curl 56."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        offset = part.stat().st_size if part.exists() else 0
        if size and offset >= size:
            return  # fetch always checks size and digest before use
        resume = bool(size and offset)
        if resume:
            print(f"断点续传 {part.name[:12]}，已下载 {offset} / {size} 字节")
        result = subprocess.run([*cmd, "-o", str(part), *(["-C", "-"] if resume else []), url])
        code = result.returncode
        if code == 60 and not ca and "-k" not in cmd:
            print("公开镜像证书不受信任，仅本次固定摘要下载跳过证书检查，仍逐层核对 SHA-256。")
            cmd.append("-k")
            if attempt < MAX_ATTEMPTS:
                continue
        if code == 33 and resume:
            raise ValueError(f"服务器或代理拒绝续传，保留 {part}。请换用支持 Range 的网络后重试")
        if code not in TRANSIENT:
            result.check_returncode()
        received = part.stat().st_size if part.exists() else 0
        if size and received >= size:
            return
        if code == 0 and not size:
            return
        if code == 0 and received <= offset:
            raise ValueError(f"镜像层没有新增数据，保留断点 {part}（{received} 字节）")
        if attempt == MAX_ATTEMPTS:
            raise ValueError(f"镜像下载中断，尝试 {attempt} 次后仍未完成，保留 {part}（{received} 字节）")
        reason = f"curl {code}" if code else "文件未收全"
        print(f"镜像下载中断（{reason}），将进行第 {attempt + 1}/{MAX_ATTEMPTS} 次尝试。")
        time.sleep(min(2 ** attempt, 15))


class _HTTPSOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise ValueError("SWR 不接受非 HTTPS 跳转")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def swr_transfer(url, part, size, ca):
    """Pull the public SGLang image. Never forward the anonymous pull token to object storage."""
    if not url.startswith(SWR_ROOT + "/"):
        raise ValueError("Unexpected SWR repository")
    context = ssl.create_default_context(cafile=ca or None)
    opener = urllib.request.build_opener(_HTTPSOnly(), urllib.request.HTTPSHandler(context=context))
    token_url = (f"https://{SWR_HOST}/swr/auth/v2/registry/auth/"
                 f"?service=dockyard&scope=repository%3A{SWR_REPO.replace('/', '%2F')}%3Apull")
    for attempt in range(1, MAX_ATTEMPTS + 1):
        offset = part.stat().st_size if size and part.exists() else 0
        if size and offset == size:
            return
        try:
            with opener.open(token_url, timeout=30) as res:
                token = json.loads(res.read(65536)).get("token")
            if not isinstance(token, str) or not token.isprintable() or not token:
                raise ValueError("SWR 匿名只读凭据不可用")
            req = urllib.request.Request(url, headers={"Accept": MANIFEST if size is None else "*/*"})
            req.add_unredirected_header("Authorization", "Bearer " + token)
            if offset:
                req.add_header("Range", f"bytes={offset}-")
            with opener.open(req, timeout=90) as res:
                if offset and (res.status != 206 or res.headers.get("Content-Range") !=
                               f"bytes {offset}-{size - 1}/{size}"):
                    raise ValueError(f"SWR 未按请求断点返回，保留 {part}")
                if not offset and res.status != 200:
                    raise ValueError("SWR 首次下载响应异常")
                limit = size if size is not None else 2 << 20
                progress = offset
                with part.open("ab" if offset else "wb") as out:
                    while True:
                        block = res.read(1 << 20)
                        if not block:
                            break
                        offset += len(block)
                        if offset > limit:
                            raise ValueError("SWR 内容超过固定清单限制")
                        out.write(block)
                        if offset - progress >= 128 << 20:
                            print(f"SWR {part.name[:12]} {offset / 2**20:.0f} / {limit / 2**20:.0f} MiB")
                            progress = offset
                if size is None or offset == size:
                    return
                reason = "内容未收全"
        except urllib.error.HTTPError as exc:
            if exc.code not in (408, 429, 500, 502, 503, 504):
                raise ValueError(f"SWR 拉取失败 HTTP {exc.code}") from None
            reason = f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as exc:
            if isinstance(getattr(exc, "reason", exc), ssl.SSLCertVerificationError):
                raise ValueError("SWR 证书校验未通过，请设置可信 UCM_CA_BUNDLE") from None
            reason = type(exc).__name__
        if attempt == MAX_ATTEMPTS:
            raise ValueError(f"SWR {reason}，已保留断点 {part}")
        print(f"SWR {reason}，第 {attempt + 1}/{MAX_ATTEMPTS} 次尝试")
        time.sleep(min(2 ** attempt, 15))


def fetch(cache, digest, size=None, *, registry=REGISTRY):
    """The manifest digest comes from the profile, every other digest from that manifest."""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("镜像摘要格式错误")
    sha = digest[7:]
    final, part = cache / sha, cache / (sha + ".part")
    for path in (final, part):
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
            raise ValueError(f"镜像缓存文件异常 {path}")
    if matches(final, sha, size):
        print("复用已校验的镜像缓存", sha[:12])
        return final
    if matches(part, sha, size):
        part.replace(final)
        return final
    if size is None or (part.exists() and part.stat().st_size >= size):
        part.unlink(missing_ok=True)
    path = "manifests" if size is None else "blobs"
    root = {REGISTRY: ROOT, SWR_REGISTRY: SWR_ROOT}[registry]
    url = f"{root}/{path}/{digest}"
    limit = (2 << 20) if size is None else max(size, MIN_BLOB_TRANSFER_LIMIT)
    progress = ["--progress-bar"] if sys.stderr.isatty() and size and size >= 1 << 20 else ["-sS"]
    cmd = ["curl", "-q", "-fL", *progress, "--proto", "=https", "--proto-redir", "=https",
           "--connect-timeout", "15", "--max-time", "7200", "--speed-time", "90",
           "--speed-limit", "1024", "--retry", "2", "--max-filesize", str(limit)]
    if size is None:
        cmd.extend(["-H", "Accept: " + MANIFEST])
    ca = os.getenv("UCM_CA_BUNDLE")
    if ca:
        cmd.extend(["--cacert", ca])
    if registry == SWR_REGISTRY:
        swr_transfer(url, part, size, ca)
    else:
        transfer(cmd, url, part, size, ca)
    if not matches(part, sha, size):
        part.unlink(missing_ok=True)
        raise ValueError(f"镜像文件大小或摘要不符 {digest}，已阻止导入")
    part.replace(final)
    return final


def docker_load(config, layers):
    """Stream the verified blobs to Docker without retagging any local image."""
    manifest = json.dumps([dict(Config=config.name + ".json", RepoTags=[],
                                Layers=[p.name + ".tar.gz" for p in layers])]).encode()
    with subprocess.Popen(["docker", "image", "load"], stdin=subprocess.PIPE) as proc:
        with proc.stdin, tarfile.open(fileobj=proc.stdin, mode="w|", bufsize=1 << 20) as archive:
            entry = tarfile.TarInfo("manifest.json")
            entry.size = len(manifest)
            archive.addfile(entry, io.BytesIO(manifest))
            archive.add(config, arcname=config.name + ".json", recursive=False)
            for layer in dict.fromkeys(layers):
                archive.add(layer, arcname=layer.name + ".tar.gz", recursive=False)
        if proc.wait():
            raise ValueError("Docker 导入失败，请检查 Docker 工作盘空间及服务日志")


def load_public_base(cache, image, source):
    registry, digest = source.split("@")
    if registry not in (REGISTRY, SWR_REGISTRY):
        raise ValueError("终端下载仅适用于已核对仓库的固定镜像")
    options = {} if registry == REGISTRY else {"registry": registry}
    cache = Path(cache)
    cache.mkdir(mode=0o700, exist_ok=True)
    if (cache.is_symlink() or cache.stat().st_uid != os.geteuid() or cache.stat().st_mode & 0o022):
        raise ValueError("请使用属于当前用户且其他用户不可写的 --image-cache 目录")
    print(f"通过宿主机终端下载基础镜像，续传目录 {cache}")
    data = json.loads(fetch(cache, digest, **options).read_bytes())
    if (data.get("mediaType") != MANIFEST or data["config"]["digest"] != image
            or not data.get("layers")):
        raise ValueError("镜像清单与固定的 Docker ID 不符")
    config = fetch(cache, image, data["config"]["size"], **options)
    spec = json.loads(config.read_bytes())
    if spec.get("os") != "linux" or spec.get("architecture") != "arm64":
        raise ValueError("基础镜像需要 linux/arm64")
    layers = []
    for i, layer in enumerate(data["layers"], 1):
        size = layer["size"]
        label = f"{size} 字节" if size < 1 << 20 else f"{size / 2**20:.1f} MiB"
        print(f"镜像层 {i}/{len(data['layers'])}  {label}  {layer['digest'][:19]}")
        layers.append(fetch(cache, layer["digest"], layer["size"], **options))
    print("镜像摘要全部通过，正在导入本机 Docker")
    docker_load(config, layers)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="校验、续传并导入固定的 ARM64 基础镜像")
    parser.add_argument("--cache", required=True, help="原有镜像缓存目录")
    parser.add_argument("--image", required=True, help="完整镜像 ID，sha256:…")
    parser.add_argument("--source", required=True, help="固定镜像来源，仓库名@sha256:…")
    args = parser.parse_args()
    load_public_base(args.cache, args.image, args.source)
