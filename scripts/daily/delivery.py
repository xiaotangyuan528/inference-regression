"""Pin one source snapshot, prepare missing releases, and wait for each fork independently."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError

import candidates
import matrix
import releases


def problem(exc):
    # Never forward subprocess output, credential files, response bodies or signed URLs.
    if isinstance(exc, HTTPError):
        return f"GitHub HTTP {exc.code}"
    if isinstance(exc, subprocess.CalledProcessError):
        return f"git exited {exc.returncode}"
    if isinstance(exc, (subprocess.TimeoutExpired, TimeoutError)):
        return "Operation timed out"
    if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError):
        return str(exc)[:256]
    return type(exc).__name__


def bump(latest):
    if latest is None:
        return "0.1.0rc1"
    series, number = latest.rsplit("rc", 1)
    return f"{series}rc{int(number) + 1}"


def _manifest(kind, version, source=None, interface=None):
    try:
        return releases.read(kind, version, source, interface)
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


def _one(kind, source, interface, auto, credential, archive, seconds, interval):
    record = {"status": "incomplete", "phase": "lookup"}
    try:
        if kind == "mooncake":
            candidates.pin(interface)
        else:
            interface = None
        versions = releases.versions(kind)
        latest = versions[0] if versions else None
        item = _manifest(kind, latest) if latest else None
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


def resolve(kinds, interface, *, auto=False, credential=None, archive=None, seconds=3000, interval=30):
    """Only the source lookup is shared. No implicit fallback to yesterday's release."""
    if type(seconds) is not int or not 1 <= seconds <= 7200 or not 0 < interval <= 600:
        raise ValueError("Invalid candidate wait budget")
    kinds = sorted(set(kinds))
    source = candidates.develop()
    print("KV_CLIENT_SOURCE=" + source, file=sys.stderr, flush=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = {kind: pool.submit(_one, kind, source, interface, auto, credential,
                                     archive, seconds, interval) for kind in kinds}
        outcomes = {kind: job.result() for kind, job in pending.items()}
    return {"source": source, "repositories": {k: r for k, (r, _) in outcomes.items()},
            "candidates": {k: item for k, (_, item) in outcomes.items() if item}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Preview candidate reuse and builds without pushing tags.")
    parser.add_argument("--config", type=Path, default=Path(__file__).resolve().parents[2] / "examples/nightly.json")
    args = parser.parse_args()
    if os.environ.get("UCM_CA_BUNDLE"):
        os.environ["SSL_CERT_FILE"] = os.environ["UCM_CA_BUNDLE"]
    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    plan = resolve({matrix.artifact(name) for name in matrix.enabled_cases(cfg)}, cfg.get("mooncake_sha", ""))
    print(json.dumps(plan, indent=2))
    sys.exit(0 if all(r["status"] == "ready" or r["phase"] == "build-required"
                      for r in plan["repositories"].values()) else 2)
