"""Pin one source snapshot, prepare missing releases, and wait for each fork independently."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
import json
import os
import re
import socket
import ssl
from pathlib import Path
import subprocess
import sys
import tarfile
import time
from urllib.error import HTTPError, URLError

import candidates
import matrix
import releases
from host_paths import ENV_FILE


def network_issue(exc):
    """Keep URLs, proxy credentials, response bodies and signed queries out of reports."""
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, socket.gaierror):
        return (f"GitHub 或代理域名解析失败。核对宿主机 DNS 及 {ENV_FILE} 的 "
                "https_proxy、no_proxy。systemd 不会自动继承登录终端的代理")
    if isinstance(reason, ssl.SSLCertVerificationError):
        return f"GitHub 证书链校验失败。请在 {ENV_FILE} 设置可信 UCM_CA_BUNDLE"
    if isinstance(exc, URLError) and not isinstance(exc, HTTPError):
        return f"GitHub 连接失败。请检查 {ENV_FILE} 的代理和宿主机网络"
    return None


def problem(exc):
    # Never forward subprocess output, credential files, response bodies or signed URLs.
    if isinstance(exc, HTTPError):
        if exc.code == 403 and exc.headers and exc.headers.get("X-RateLimit-Remaining") == "0":
            return "GitHub API 请求次数已用完，请在额度恢复后重试。蓝区出包可用 delivery.py --build"
        return f"GitHub HTTP {exc.code}"
    issue = network_issue(exc)
    if issue:
        return issue
    if isinstance(exc, subprocess.CalledProcessError):
        return f"git exited {exc.returncode}"
    if isinstance(exc, (subprocess.TimeoutExpired, TimeoutError)):
        return "Operation timed out"
    if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError):
        return str(exc)[:256]
    return type(exc).__name__


def bump(latest):
    if latest is None:
        return candidates.SOURCES["initial_version"]
    series, number = latest.rsplit("rc", 1)
    return f"{series}rc{int(number) + 1}"


def replay_wheel(version, *, get=None):
    """An explicitly requested trial never falls back from a failed develop selection."""
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+rc[0-9]+", version):
        raise ValueError("Invalid replay Wheel version")
    item = releases.read("wheel", version, get=get)
    return dict(source=item["source_sha"], candidates={"wheel": item},
                repositories={"wheel": dict(status="ready", phase="replay", version=version)})


def _manifest(kind, version, source=None, interface=None, **transport):
    try:
        return releases.read(kind, version, source, interface, **transport)
    except HTTPError as exc:
        if exc.code != 404:
            raise
        return None


def _pending(marker, version, source, interface, seconds):
    if not marker or not marker.is_file():
        return 0
    data = json.loads(marker.read_text(encoding="utf-8"))
    if (data["version"], data["source"], data["interface"]) != (version, source, interface):
        return 0
    return max(0, seconds - max(0, time.time() - data["started"]))


def _one(kind, source, interface, auto, credential, archive, seconds, interval, transport, refs):
    record = {"status": "incomplete", "phase": "lookup", "source": source}
    try:
        if kind == "mooncake":
            candidates.pin(interface)
        else:
            interface = None
        versions = releases.versions(kind, **refs)
        latest = versions[0] if versions else None
        item = _manifest(kind, latest, **transport) if latest else None
        record["latestTagVersion"] = latest
        if item:
            record["latestSource"] = item["source_sha"]
            if item["source_sha"] == source and item.get("mooncake_sha") == interface:
                return dict(record, status="ready", phase="reuse", version=latest), item
        marker = archive / (kind + "-pending.json") if archive else None
        remaining = _pending(marker, latest, source, interface, seconds) if latest and not item else 0
        # The authorized blue builder can recover an orphan tag even if another
        # producer made it or the previous local waiting window has expired.
        recovery = None
        if auto and kind == "wheel" and credential is not None:
            import wheel_recovery
            recovery = wheel_recovery.Recovery(credential)
            if latest and not item and not remaining and recovery.matches(latest, source):
                remaining = seconds
                record["resumedTag"] = True
        version = latest if remaining else bump(latest)
        record.update(version=version, phase="waiting" if remaining else "build-required")
        if not auto:
            return dict(record, error="Required candidate is not available for the pinned source"), None
        if not remaining:
            record["phase"] = "trigger"
            candidates.trigger(kind, version, source, interface, credential)
            # A restart during a build should wait on its original immutable tag.
            if marker:
                tmp = marker.with_suffix(".tmp")
                tmp.write_text(json.dumps(dict(version=version, source=source, interface=interface,
                                               started=time.time())), encoding="utf-8")
                tmp.replace(marker)
            remaining = seconds
            record["triggered"] = True
        record["phase"] = "waiting"
        print(f"{kind} {version}: waiting for the pinned Release", flush=True)
        deadline = time.monotonic() + remaining
        if recovery:
            earliest = time.monotonic() + wheel_recovery.GRACE
        while True:
            item = _manifest(kind, version, source, interface)
            if item:
                if record.get("recoveredManifest") and record["recoveredManifest"] != item["lock"]:
                    raise ValueError("Public manifest differs from the validated build")
                return dict(record, status="ready", phase="built"), item
            if recovery and time.monotonic() >= earliest:
                record["phase"] = "wheel-recovery"
                recovery.tick(record)
                record["phase"] = "waiting"
                if recovery.completed:
                    recovery = None
                    continue
            delay = min(interval, deadline - time.monotonic())
            if delay <= 0:
                raise TimeoutError("Release wait expired")
            time.sleep(delay)
    except (HTTPException, OSError, ValueError, TypeError, KeyError, IndexError,
            subprocess.SubprocessError) as exc:
        return dict(record, error=problem(exc)), None


def resolve(kinds, interface, *, auto=False, credential=None, archive=None, seconds=3000, interval=30,
            get=None, from_git=False):
    """Only the source lookup is shared. No implicit fallback to yesterday's release."""
    if type(seconds) is not int or not 1 <= seconds <= 7200 or not 0 < interval <= 600:
        raise ValueError("Invalid candidate wait budget")
    kinds = sorted(set(kinds))
    if get is not None and (auto or credential or from_git):
        raise ValueError("Custom download transport is read-only")
    transport = {"get": get} if get is not None else {}
    refs = {"from_git": True} if from_git else transport
    source = candidates.develop(**refs)
    print("KV_CLIENT_SOURCE=" + source, file=sys.stderr, flush=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = {kind: pool.submit(_one, kind, source, interface, auto, credential,
                                     archive, seconds, interval, transport, refs) for kind in kinds}
        outcomes = {}
        for kind, job in pending.items():
            try:
                outcomes[kind] = job.result()
            except Exception as exc:
                # A malformed API response or adapter defect must not discard the
                # validated candidate from another fork. Never include raw secrets.
                outcomes[kind] = (dict(status="incomplete", phase="producer",
                                       error=type(exc).__name__), None)
    return {"source": source, "repositories": {k: r for k, (r, _) in outcomes.items()},
            "candidates": {k: item for k, (_, item) in outcomes.items() if item}}


def prepare(cfg, *, both=False, build=False, verify=False, state_dir=None, credential=None):
    """Blue-side producer. Never promote a candidate or require an NPU or Docker."""
    kinds = set(candidates.BUILD_KINDS.values()) if both else matrix.kinds(cfg)
    if build:
        if (os.environ.get("GIT_SSL_NO_VERIFY") or os.environ.get("HARNESS_ALLOW_INSECURE_TLS") == "1"
                or os.environ.get("UCM_DAILY_INSECURE_DOWNLOADS", "0") != "0"):
            raise ValueError("Blue candidate builds require verified HTTPS")
        if state_dir is None:
            raise ValueError("Missing candidate state directory")
        state_dir.mkdir(parents=True, exist_ok=True)
    plan = resolve(kinds, cfg.get("mooncake_sha", ""), auto=build, from_git=build,
                   credential=(credential or candidates.LOCAL_GIT) if build else None,
                   archive=state_dir if build else None, seconds=cfg["build_wait_seconds"],
                   interval=cfg.get("build_poll_seconds", 30))
    if build or verify:
        for kind, item in list(plan["candidates"].items()):
            row = plan["repositories"][kind]
            try:
                releases.verify_packages({kind: item})
                row["download"] = "verified"
            except (HTTPException, OSError, ValueError, KeyError, TypeError, IndexError, tarfile.TarError,
                    subprocess.SubprocessError) as exc:
                row.update(status="incomplete", phase="verify", error=problem(exc))
                del plan["candidates"][kind]
    return plan


def main(argv=None):
    parser = argparse.ArgumentParser(description="Preview by default. --build creates missing candidate tags only.")
    parser.add_argument("--config", type=Path, default=matrix.plans.DEFAULT)
    parser.add_argument("--both", action="store_true", help="Include both forks regardless of daily activation")
    parser.add_argument("--build", action="store_true", help="Push missing candidate tags, wait and verify")
    parser.add_argument("--verify", action="store_true", help="Download and inspect the archives without pushing")
    parser.add_argument("--state-dir", type=Path, default=matrix.plans.ROOT / "runs/blue-candidates")
    args = parser.parse_args(argv)
    if os.environ.get("UCM_CA_BUNDLE"):
        os.environ["GIT_SSL_CAINFO"] = os.environ["SSL_CERT_FILE"] = os.environ["UCM_CA_BUNDLE"]
    try:
        plan = prepare(matrix.plans.load(args.config), both=args.both, build=args.build,
                       verify=args.verify, state_dir=args.state_dir, credential=os.environ.get("UCM_BUILD_TOKEN_FILE"))
    except (HTTPException, OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        print(problem(exc), file=sys.stderr)
        return 2
    print(json.dumps(plan, indent=2))
    preview = not args.build and not args.verify
    return 0 if all(r["status"] == "ready" or (preview and r["phase"] == "build-required")
                    for r in plan["repositories"].values()) else 2


if __name__ == "__main__":
    sys.exit(main())
