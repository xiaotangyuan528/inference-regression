"""Resolve one immutable input for a batch. No implicit fallback to a cached version."""
import hashlib
import json
from pathlib import Path
import re
import tarfile
import time

import delivery
from batch_record import ERRORS
import public_downloads
import releases
import nightly_wheel
import nightly_github
import artifact_mirror
from download import validate


def local_item(kind, folder, pin, interface):
    if not re.fullmatch("[a-f0-9]{64}", pin):
        raise ValueError("本地候选清单需要 --manifest-sha256 或站点配置 " + public_downloads.PINS[kind])
    manifest = folder / (kind + "-result.json")
    if (folder.is_symlink() or not folder.is_dir() or manifest.is_symlink()
            or not manifest.is_file() or manifest.stat().st_size > 65536):
        raise ValueError(f"缺少有效的本地清单 {manifest}")
    raw = manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("本地候选清单 SHA-256 不匹配")
    version = json.loads(raw)["version"]
    base = releases.release_base(kind, version)
    data = validate(raw, base, kind == "mooncake", expected_mc=interface)
    file = folder / "dist" / data["filename"]
    if not (folder / "dist").exists():
        file = folder / data["filename"]
    if file.is_symlink() or file.parent.is_symlink() or not file.is_file():
        raise ValueError(f"缺少本地制品 {file.name}")
    if releases.file_sha256(file) != data["sha256"]:
        raise ValueError("本地制品 SHA-256 不匹配")
    return releases.selection(data, base, pin)


def select(options, kinds, env, folder, cfg, check, pins, *, started=None, timed=False):
    interface = cfg.get("mooncake_sha", "")
    if nightly_wheel.enabled(env) and not (options.local or options.version):
        environment = cfg.get("environment")
        nightly_wheel.check_policy(env, environment)
        if "wheel" not in kinds or pins:
            raise ValueError("Nightly 需要启用 Wheel 用例及可信 HTTPS")
        wait = cfg.get("build_wait_seconds", 3000) if timed and not check else 0
        # Polling public Releases also reads tag and build metadata. Keep anonymous requests bounded.
        interval = max(300, cfg.get("build_poll_seconds", 300))
        dispatch = {}
        if (environment == "a5" and wait > 0 and not options.trial and env.get("UCM_DAILY_DRILL") != "1"
                and env.get(nightly_github.DISPATCH) == "1"):
            dispatch["dispatch_receipt"] = folder / "nightly-dispatch.json"
        result = nightly_wheel.select(time.time() if started is None else started, environment,
                                      wait=wait, interval=interval, env=env, **dispatch)
        for kind in kinds - {"wheel"}:
            result["repositories"][kind] = dict(status="incomplete", phase="selection",
                                                error="当前 Nightly 仅提供 KV Client Wheel")
        return result
    mirror = "" if options.local else artifact_mirror.configured(env)
    if mirror:
        return artifact_mirror.resolve(mirror, kinds, interface, releases.selection, options.version)
    transport = {"get": public_downloads.public_get} if pins else {}
    if options.local or options.version:
        kind, = kinds
        if options.local:
            trusted = options.manifest or env.get(public_downloads.PINS[kind], "")
            item = local_item(kind, Path(options.local), trusted, interface)
        elif kind == "wheel":
            return delivery.replay_wheel(options.version, **transport)
        else:
            item = releases.read(kind, options.version, interface=interface, **transport)
        return dict(source=item["source_sha"], candidates={kind: item},
                    repositories={kind: dict(status="ready", phase="local" if options.local else "replay",
                                              version=item["version"])})
    auto = not check and env.get("UCM_AUTO_BUILD") == "1"
    return delivery.resolve(
        kinds, interface, auto=auto, archive=folder.parent,
        credential=env.get("UCM_BUILD_TOKEN_FILE") if auto else None,
        seconds=cfg.get("build_wait_seconds", 3000), interval=cfg.get("build_poll_seconds", 30),
        **transport)


STAGE_ERRORS = ERRORS + (tarfile.TarError,)


def stage(result, kinds, directory, interface, pins, options, mirror):
    """Stage one verified candidate per kind. A broken archive affects only its own consumers."""
    for kind in sorted(kinds & result["candidates"].keys()):
        transfer_start = time.monotonic()
        repo = result["repositories"].get(kind)
        if not isinstance(repo, dict) or repo.get("status") != "ready":
            result["repositories"][kind] = dict(status="incomplete", phase="selection",
                                                error="候选缺少对应的仓库就绪记录")
            del result["candidates"][kind]
            continue
        try:
            item = result["candidates"][kind]
            verified = releases.stage(kind, item, directory / kind, result["source"], interface,
                                      **({"manifest_sha": pins[kind]} if pins else {}),
                                      **({"staged": Path(options.local)} if options.local else {}),
                                      **({"mirror": mirror} if mirror else {}))
            if "nightly" in item and verified is False:
                result["downloadTlsVerified"] = False
            repo["download"] = "verified"
        except Exception as exc:
            message = delivery.problem(exc) if isinstance(exc, STAGE_ERRORS) else type(exc).__name__
            repo.update(status="incomplete", phase="download", error=message)
            del result["candidates"][kind]
        finally:
            repo["downloadSeconds"] = round(time.monotonic() - transfer_start, 3)
