"""Authenticated selection always precedes a content-addressed local copy."""
import hashlib
import json
from pathlib import Path
import re
import tempfile
from uuid import uuid4

import artifact_specs
import download
import plugin
import nightly_contract
import releases
import workspace


def identity(kind, provider, item, source, interface):
    spec = artifact_specs.get(kind)
    filename = spec.filename.format(version=item["version"])
    platform, runtime = "linux_aarch64", "ascend"
    proof = item.get("nightly")
    if (provider == "nightly" and kind == "wheel" and isinstance(proof, dict)
            and nightly_contract.is_joint(proof.get("tag"))):
        target = nightly_contract.joint_target(proof.get("environment"), item["version"])
        filename, platform, runtime = target["filename"], target["platform"], target["runtime"]
    if (not re.fullmatch("[a-f0-9]{40}", source) or source != item["source_sha"]
            or not re.fullmatch("[a-f0-9]{64}", item["lock"])
            or not re.fullmatch("[a-f0-9]{64}", item["sha256"])
            or filename != item["filename"]
            or Path(item["filename"]).name != item["filename"]
            or (spec.interface and (not interface or item.get("mooncake_sha") != interface))):
        raise ValueError("制品与批次锁定的来源、版本、接口或摘要不一致")
    if provider == "nightly":
        if kind != "wheel" or "nightly" not in item:
            raise ValueError("缺少 Nightly 来源证据")
    elif item["base"] != releases.release_base(kind, item["version"]) or "nightly" in item:
        raise ValueError("制品仓库或渠道不匹配")
    fields = dict(kind=kind, provider=provider, platform=platform, runtime=runtime, backend="FAKE",
                  interface=interface if spec.interface else "", **{
                      k: item[k] for k in ("base", "version", "sha256", "source_sha", "lock", "filename")})
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def check(folder, kind, item):
    if not workspace.safe(folder) or not folder.is_dir():
        raise ValueError("候选目录不可信")
    paths = [folder / artifact_specs.get(kind).manifest, folder / "ucm-commit.txt",
             folder / "dist" / item["filename"], folder / (kind + ".sha256")]
    if "nightly" in item:
        paths.append(folder / "SHA256SUMS")
    if any(not workspace.safe(path) or not path.is_file() or path.stat().st_nlink != 1
           or (path.parent == folder and path.stat().st_size > 65536) for path in paths):
        raise ValueError("候选目录不完整或存在不安全的文件")
    if (paths[3].read_text().strip() != f"{item['sha256']}  dist/{item['filename']}"
            or (kind == "mooncake" and paths[2].stat().st_size > 128 * 1024 * 1024)):
        raise ValueError("缓存校验文件或大小异常")
    releases.verify_local(kind, item, folder)
    if kind == "mooncake":
        plugin.inspect_bundle(paths[2])


def materialize(kind, item, output, source, interface, provider, root, repo):
    """Readers never observe partial writes. Corrupt cache entries cannot change a selection."""
    import fcntl
    key = identity(kind, provider, item, source, interface)
    pool = workspace.ensure(root / ("wheels" if kind == "wheel" else kind))
    cached = pool / key
    with workspace.lock(pool / (key + ".lock")) as handle:
        # The host batch lock normally serializes writes. Never wait on a stuck cache writer.
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if cached.is_symlink():
            raise ValueError("缓存路径不能是符号链接")
        repo.update(cacheKey=key, cache="miss")
        if cached.exists():
            try:
                check(cached, kind, item)
            except Exception:
                # Keep the old tree intact for diagnosis. Never recursively delete a foreign path.
                cached.rename(pool / (".invalid-" + uuid4().hex))
                repo["cache"] = "replaced"
            else:
                repo["cache"] = "hit"
        with tempfile.TemporaryDirectory(prefix=".stage-", dir=pool) as tmp:
            if not cached.exists():
                incoming = Path(tmp) / "input"
                verified = releases.stage(kind, item, incoming, source, interface)
                check(incoming, kind, item)
                if verified is False:
                    repo["cache"] = "bypass"
                    cached = incoming
                else:
                    incoming.rename(cached)
            output.mkdir()
            download.download(item["base"], output, plugin=kind == "mooncake", expected_source=source,
                              expected_mc=interface, lock=item["lock"], staged=cached)
            releases.verify_local(kind, item, output)
    return repo["cache"] != "bypass"
