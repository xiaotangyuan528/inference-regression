"""Linux Docker batch controller. DSH controls every individual workflow."""
import argparse
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

import matrix
from evidence import decision_failure, document, verify_decisions
import preflight
import releases

ERRORS = (HTTPException, ValueError, TypeError, OSError, KeyError, IndexError, subprocess.SubprocessError)


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    for delay in (0.02, 0.05, 0.1, 0.2, None):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def describe(exc):
    if isinstance(exc, subprocess.CalledProcessError):
        return f"{Path(exc.cmd[0]).name} exited {exc.returncode}"
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"{Path(exc.cmd[0]).name} timed out"
    return str(exc)[:512]


def expand(cfg):
    rows = {}
    if not cfg["cases"] or set(cfg["cases"]) - set(matrix.IDS):
        raise ValueError("Unknown or empty case list")
    for name, spec in cfg["cases"].items():
        row = {**cfg["defaults"], **spec}
        row["image"], row["image_source"] = preflight.image_spec(cfg["images"][row["image"]])
        if not re.fullmatch("sha256:[0-9a-f]{64}", row["image"]):
            raise ValueError(f"{name}: pin a full local image ID")
        for key in ("ready_seconds", "timeout_seconds", "min_free_hbm_mb", "min_disk_gib", "port"):
            if type(row[key]) is not int or row[key] <= 0:
                raise ValueError(f"{name}: invalid {key}")
        if (row["port"] > 65535 or row["ready_seconds"] >= 3600
                or row["timeout_seconds"] <= 2 * row["ready_seconds"]
                or not re.fullmatch("[1-9][0-9]*[gGmM]", row["shm_size"])):
            raise ValueError(f"{name}: invalid port, shm or timeout budget")
        if (not Path(row["model"]).is_absolute() or not isinstance(row["devices"], str)
                or not re.fullmatch("[0-9]+(,[0-9]+)*", row["devices"])):
            raise ValueError(f"{name}: missing model or NPU allocation")
        if matrix.artifact(name) == "mooncake" and not Path(row["mooncake"]).is_absolute():
            raise ValueError("Expected absolute Mooncake config path")
        rows[name] = row
    return rows


def collect(session, name, rc, lock):
    record = document(session / "daily-result.json")
    run = (session / "run-id").read_text().strip()
    if (not re.fullmatch("[a-f0-9-]{36}", run) or record["runId"] != run
            or record["mode"] != "dsh" or record["exitCode"] != rc
            or int((session / "exit-code").read_text()) != rc):
        raise ValueError("Invalid DSH session report")
    if rc != 0 and (record["status"] not in {"failed", "incomplete", "workflow_error"}
                    or (record["status"] == "failed" and rc != 1)
                    or (record["status"] == "workflow_error" and rc != 3)):
        raise ValueError("Conflicting workflow result")
    verified = {}
    if rc == 0:
        kind = matrix.artifact(name)
        manifest = (session / run / "output" / (kind + "-result.json")).read_bytes()
        if (record["status"] != "passed" or record["phase"] != "passed"
                or hashlib.sha256(manifest).hexdigest() != lock
                or document(session / "case.json")["id"] != name):
            raise ValueError("Candidate or case does not match batch")
        verified["decisionCount"] = verify_decisions(session / run)
    return dict(runId=run, status=record["status"], phase=record["phase"], **verified,
                report=str(session / "daily-result.json"))


def execute(name, row, cmd, env, folder, entry, check):
    entry["resources"] = preflight.inspect(row, name, env, folder)
    if check:
        entry["status"] = "ready"
        return 0
    entry["phase"] = "docker"
    index = folder / name
    env.pop("UCM_XIAOLUBAN_TOKEN", None)
    env.pop("UCM_XIAOLUBAN_RECEIVER", None)
    env.update(UCM_SESSION_INDEX=str(index), UCM_NOTIFY_WHEN="off")
    actual = subprocess.run(cmd, env=env).returncode
    entry["processExit"] = actual
    if actual < 0 or actual in (130, 143):
        raise InterruptedError("Docker wrapper interrupted")
    session = Path(index.read_text().strip()).resolve(strict=True)
    if session.parent != folder.parent or not session.name.startswith("daily-dsh."):
        raise ValueError("Unexpected session path")
    entry["session"] = str(session)
    entry["phase"] = "report-validation"
    entry.update(collect(session, name, actual, row["manifest_lock"]))
    if actual:
        if actual == 124:
            entry["error"] = "Workflow timeout"
        detail = session / entry["runId"] / "result.json"
        if detail.is_file():
            result = document(detail)
            if result.get("orchestratorError"):
                entry["phase"] = "orchestration"
                entry["error"] = decision_failure(session, detail.parent, result["orchestratorError"])
            else:
                steps = result.get("steps")
                if isinstance(steps, dict) and isinstance(steps.get(entry["phase"]), dict):
                    entry["stepExitCode"] = steps[entry["phase"]].get("exitCode")
    # e.g. test -s, docker and git can all exit 1 without any business assertion failing.
    if actual == 1 and entry["status"] == "failed":
        return 1
    if actual == 3 and entry["status"] == "workflow_error":
        return 3
    return 2 if actual else 0


def batch(config, folder, env, check=False):
    result = {"batch": folder.name, "mode": "check" if check else "dsh",
              "status": "incomplete", "phase": "configuration", "started": time.time(), "cases": {}}
    target = folder / "summary.json"
    code = 2
    try:
        raw = config.read_bytes()
        result["configurationSha256"] = hashlib.sha256(raw).hexdigest()
        cfg = json.loads(raw)
        if not isinstance(cfg, dict) or not isinstance(cfg.get("cases"), dict):
            raise ValueError("Expected JSON configuration with a cases mapping")
        rows = expand(cfg)
        if not check and set(rows) != set(matrix.IDS):
            raise ValueError("Nightly requires all five cases. Use matrix.py for individual diagnostics.")
        if (env.get("UCM_DAILY_INSECURE_DOWNLOADS", "0") != "0"
                or env.get("GIT_SSL_NO_VERIFY") or env.get("HARNESS_ALLOW_INSECURE_TLS") == "1"):
            raise ValueError("Verified HTTPS required")
        if not check:
            if env.get("UCM_NOTIFY_WHEN", "failure") not in ("off", "always", "failure"):
                raise ValueError("Invalid notification policy")
            if env.get("UCM_NOTIFY_WHEN") != "off" and not all(
                    env.get(k) for k in ("UCM_XIAOLUBAN_TOKEN", "UCM_XIAOLUBAN_RECEIVER")):
                result["notificationWarning"] = "Missing notification credentials"
            for key in ("UCM_DSH_API_KEY", "UCM_DSH_MODEL", "UCM_DSH_UPSTREAM"):
                if not env.get(key):
                    raise ValueError("Missing " + key)
            endpoint = urlsplit(env["UCM_DSH_UPSTREAM"])
            if (endpoint.scheme not in ("http", "https") or not endpoint.hostname
                    or endpoint.username is not None or endpoint.password is not None
                    or endpoint.query or endpoint.fragment or endpoint.path != "/v1/messages"):
                raise ValueError("Use an HTTP(S) DSH endpoint ending in /v1/messages without credentials")
        for key in ("UCM_DAILY_WHEEL_BASE", "UCM_DAILY_MOONCAKE_BASE", "UCM_RELEASE_LOCK"):
            env.pop(key, None)
        env["UCM_DAILY_MC_SHA"] = cfg["mooncake_sha"]
        if not check and env.get("UCM_KEEP_DAYS"):
            from retention import expire
            result["phase"] = "retention"
            expire(folder.parent, int(env["UCM_KEEP_DAYS"]))
        result["phase"] = "release-selection"
        choice = releases.select(rows, cfg["mooncake_sha"])
        result["candidates"] = choice
        for name, row in rows.items():
            kind = matrix.artifact(name)
            item = choice[kind]
            row["manifest_lock"] = item["lock"]
            env["UCM_DAILY_" + kind.upper() + "_BASE"] = item["base"]
            env["UCM_DAILY_SDK_SHA"] = item["source_sha"]
        result["phase"] = "cases"
        save(target, result)

        def run(name, cmd, child):
            entry = result["cases"][name] = dict(status="incomplete", phase="preflight")
            save(target, result)
            try:
                rc = execute(name, rows[name], cmd, child, folder, entry, check)
            except InterruptedError:
                raise
            except ERRORS as exc:
                entry["status"] = "incomplete"
                entry["error"] = describe(exc)
                rc = 2
            entry["exitCode"] = rc
            save(target, result)
            return rc

        code = matrix.submit(rows, env, runner=run)
        if set(result["cases"]) != set(rows):
            code = 2
        result["status"] = {0: "ready" if check else "passed", 1: "failed",
                            2: "incomplete", 3: "workflow_error"}[code]
        result["phase"] = "finished"
    except ERRORS as exc:
        code = 2
        result["error"] = describe(exc)
        print("Batch error:", result["error"], file=sys.stderr)
    finally:
        result.update(exitCode=code, finished=time.time())
        save(target, result)
    return code


def notify(folder, code, env):
    when = env.get("UCM_NOTIFY_WHEN", "failure")
    if when not in ("failure", "always") or (when == "failure" and code == 0):
        return
    (folder / "run-id").write_text(folder.name)
    (folder / "mode").write_text("dsh")
    (folder / "exit-code").write_text(str(code))
    env = {k: v for k, v in env.items() if k != "UCM_DSH_API_KEY"}
    with (folder / "notification.log").open("w") as log:
        subprocess.run([sys.executable, str(Path(__file__).with_name("notify.py")), str(folder)],
                       env=env, stdout=log, stderr=subprocess.STDOUT)


def main():
    import fcntl
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    env = dict(os.environ)
    if env.get("UCM_CA_BUNDLE"):
        os.environ["SSL_CERT_FILE"] = os.environ["GIT_SSL_CAINFO"] = env["UCM_CA_BUNDLE"]
    archive = Path(env.get("UCM_DAILY_ARCHIVE") or "/data/zsx/reports/ucm-daily").resolve()
    env["UCM_DAILY_ARCHIVE"] = str(archive)
    archive.mkdir(parents=True, exist_ok=True)
    with (archive / "nightly.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Daily batch already running", file=sys.stderr)
            return 2
        folder = Path(tempfile.mkdtemp(prefix="batch.", dir=archive))
        print("BATCH_REPORT=" + str(folder / "summary.json"), flush=True)
        code = batch(args.config, folder, env, args.check)
        if not args.check:
            notify(folder, code, env)
        return code


if __name__ == "__main__":
    sys.exit(main())
