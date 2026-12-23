"""Fetch an explicitly pinned public base via the trial host's HTTPS proxy."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile

REGISTRY = "quay.io/ascend/vllm-ascend"
ROOT = "https://quay.io/v2/ascend/vllm-ascend"
MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"


def matches(path, sha, size):
    if not path.is_file() or (size is not None and path.stat().st_size != size):
        return False
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 << 20), b""):
            digest.update(block)
    return digest.hexdigest() == sha


def fetch(cache, digest, size=None):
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
    url = f"{ROOT}/{path}/{digest}"
    progress = ["--progress-bar"] if sys.stderr.isatty() and size and size >= 1 << 20 else ["-sS"]
    cmd = ["curl", "-q", "-fL", *progress, "--proto", "=https", "--proto-redir", "=https",
           "--connect-timeout", "15", "--max-time", "7200", "--speed-time", "90",
           "--speed-limit", "1024", "--retry", "2", "--max-filesize", str(size or (2 << 20)),
           "-o", str(part)]
    if size is None:
        cmd.extend(["-H", "Accept: " + MANIFEST])
    ca = os.getenv("UCM_CA_BUNDLE")
    if ca:
        cmd.extend(["--cacert", ca])
    resume = part.exists() and part.stat().st_size > 0
    while True:
        result = subprocess.run([*cmd, *(["-C", "-"] if resume else []), url])
        if result.returncode == 60 and not ca and "-k" not in cmd:
            print("公开镜像证书不受信任，仅本次固定摘要下载跳过证书检查，仍逐层核对 SHA-256。")
            cmd.append("-k")
        elif result.returncode in (22, 33) and resume:
            print("代理不支持续传或拒绝了分段请求，尝试从头下载本层。")
            resume = False
        else:
            result.check_returncode()
            break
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
    if registry != REGISTRY:
        raise ValueError(f"终端下载仅适用于 {REGISTRY} 的固定镜像")
    cache = Path(cache)
    cache.mkdir(mode=0o700, exist_ok=True)
    if (cache.is_symlink() or cache.stat().st_uid != os.geteuid() or cache.stat().st_mode & 0o022):
        raise ValueError("请使用属于当前用户且其他用户不可写的 --image-cache 目录")
    print(f"通过宿主机终端下载基础镜像，续传目录 {cache}")
    data = json.loads(fetch(cache, digest).read_bytes())
    if (data.get("mediaType") != MANIFEST or data["config"]["digest"] != image
            or not data.get("layers")):
        raise ValueError("镜像清单与固定的 Docker ID 不符")
    config = fetch(cache, image, data["config"]["size"])
    spec = json.loads(config.read_bytes())
    if spec.get("os") != "linux" or spec.get("architecture") != "arm64":
        raise ValueError("基础镜像需要 linux/arm64")
    layers = []
    for i, layer in enumerate(data["layers"], 1):
        print(f"镜像层 {i}/{len(data['layers'])}  {layer['size'] / 2**20:.1f} MiB  {layer['digest'][:19]}")
        layers.append(fetch(cache, layer["digest"], layer["size"]))
    print("镜像摘要全部通过，正在导入本机 Docker")
    docker_load(config, layers)
