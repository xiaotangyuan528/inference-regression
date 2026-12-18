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
import time
from urllib.error import HTTPError, URLError

import candidates
import matrix
import releases


def network_issue(exc):
    """Keep URLs, proxy credentials, response bodies and signed queries out of reports."""
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, socket.gaierror):
        return ("GitHub 或代理域名解析失败。核对宿主机 DNS 及 /etc/ucm-daily/daily.env 的 "
                "https_proxy、no_proxy。systemd 不会自动继承登录终端的代理")
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "GitHub 证书链校验失败。请在 /etc/ucm-daily/daily.env 设置可信 UCM_CA_BUNDLE"
    if isinstance(exc, URLError) and not isinstance(exc, HTTPError):
        return "GitHub 连接失败。请检查 /etc/ucm-daily/daily.env 的代理和宿主机网络"
    return None


def problem(exc):
    # Never forward subprocess output, credential files, response bodies or signed URLs.
    if isinstance(exc, HTTPError):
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


def _one(kind, source, interface, auto, credential, archive, seconds, interval, transport):
    record = {"status": "incomplete", "phase": "lookup"}
    try:
        if kind == "mooncake":
            candidates.pin(interface)
        else:
            interface = None
        versions = releases.versions(kind, **transport)
        latest = versions[0] if versions else None
        item = _manifest(kind, latest, **transport) if latest else None
        record["latestTagVersion"] = latest
        if item:
            record["latestSource"] = item["source_sha"]
            if item["source_sha"] == source and item.get("mooncake_sha") == interface:
                return dict(record, status="ready", phase="reuse", version=latest), item
        marker = archive / (kind + "-pending.json") if archive else None
        remaining = _pending(marker, latest, source, interface, seconds) if latest and not item else 0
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
        while True:
            item = _manifest(kind, version, source, interface)
            if item:
                return dict(record, status="ready", phase="built"), item
            delay = min(interval, deadline - time.monotonic())
            if delay <= 0:
                raise TimeoutError("Release wait expired")
            time.sleep(delay)
    except (HTTPException, OSError, ValueError, TypeError, KeyError, IndexError,
            subprocess.SubprocessError) as exc:
        return dict(record, error=problem(exc)), None


def resolve(kinds, interface, *, auto=False, credential=None, archive=None, seconds=3000, interval=30, get=None):
    """Only the source lookup is shared. No implicit fallback to yesterday's release."""
    if type(seconds) is not int or not 1 <= seconds <= 7200 or not 0 < interval <= 600:
        raise ValueError("Invalid candidate wait budget")
    kinds = sorted(set(kinds))
    if get is not None and (auto or credential):
        raise ValueError("Custom download transport is read-only")
    transport = {"get": get} if get is not None else {}
    source = candidates.develop(**transport)
    print("KV_CLIENT_SOURCE=" + source, file=sys.stderr, flush=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = {kind: pool.submit(_one, kind, source, interface, auto, credential,
                                     archive, seconds, interval, transport) for kind in kinds}
        outcomes = {kind: job.result() for kind, job in pending.items()}
    return {"source": source, "repositories": {k: r for k, (r, _) in outcomes.items()},
            "candidates": {k: item for k, (_, item) in outcomes.items() if item}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Preview candidate reuse and builds without pushing tags.")
    parser.add_argument("--config", type=Path, default=matrix.plans.DEFAULT)
    args = parser.parse_args()
    if os.environ.get("UCM_CA_BUNDLE"):
        os.environ["SSL_CERT_FILE"] = os.environ["UCM_CA_BUNDLE"]
    cfg = matrix.plans.load(args.config)
    plan = resolve(matrix.kinds(cfg), cfg.get("mooncake_sha", ""))
    print(json.dumps(plan, indent=2))
    sys.exit(0 if all(r["status"] == "ready" or r["phase"] == "build-required"
                      for r in plan["repositories"].values()) else 2)
