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

import delivery
import images
import matrix
import promotion
import releases
from evidence import decision_failure, document, service_context, verify_decisions
import preflight
from case_config import resolve as resolve_case
from criteria import phases, required_checks, valid_report
import plans

ERRORS = (HTTPException, OverflowError, ValueError, TypeError, OSError, KeyError, IndexError, subprocess.SubprocessError)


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


def expand_case(cfg, name):
    spec = cfg["cases"][name]
    if not isinstance(spec, dict):
        raise ValueError("Expected a case mapping")
    row = {**cfg["defaults"], **spec}
    if cfg.get("version") != 2:
        row["profile"] = plans.definition(name)
    row["image"], row["image_source"] = images.image_spec(cfg["images"][row["image"]])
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
    if matrix.artifact(name, row) == "mooncake" and not Path(row["mooncake"]).is_absolute():
        raise ValueError("Expected absolute Mooncake config path")
    if not isinstance(row.get("variant", "default"), str):
        raise ValueError("Invalid model variant")
    return row


def blocked(phase, message):
    return dict(status="incomplete", phase=phase, error=message, exitCode=2)


def collect(session, name, rc, lock, profile=None):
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
        profile = profile or plans.definition(name)
        kind = plans.ARTIFACT[profile["connector"]]
        output = session / run / "output"
        manifest = (output / (kind + "-result.json")).read_bytes()
        if (record["status"] != "passed" or record["phase"] != "passed"
                or hashlib.sha256(manifest).hexdigest() != lock
                or document(session / "case.json")["id"] != name):
            raise ValueError("Candidate or case does not match batch")
        verified["decisionCount"] = verify_decisions(session / run, profile["workflow"])
        for phase in phases(profile):
            if not valid_report(document(output / phase / "test-report.json"), name, phase, profile):
                raise ValueError(f"Invalid {phase} assertions")
    return dict(runId=run, status=record["status"], phase=record["phase"], **verified,
                report=str(session / "daily-result.json"))


def verify_runtime(session, name, row):
    """Validate recorded Docker, hardware and model choices even when the RC gate is inactive."""
    if (session / "image-id.txt").read_text().strip() != row["image"]:
        raise ValueError("Running image differs from deployment configuration")
    if (session / "physical-npus.txt").read_text().strip() != row["devices"]:
        raise ValueError("Physical devices differ from deployment configuration")
    framework = (session / "framework-commit.txt").read_text().strip()
    if not re.fullmatch("[0-9a-f]{40}", framework):
        raise ValueError("Missing framework revision")
    logical = ",".join(str(i) for i in range(len(row["devices"].split(","))))
    expected = resolve_case(name, row["model"], logical, variant=row.get("variant", "default"),
                            profile=row.get("profile"))
    expected["model_path"] = "/models/daily"
    if document(session / "case.json") != expected:
        raise ValueError("Running model profile differs from the selected case")
    return framework


def execute(name, row, cmd, env, folder, entry, check, catalog=None):
    if row.get("profile"):
        frozen = folder / "plans" / name / "case.json"
        entry["planSha256"] = plans.digest(row["profile"])
        if plans.digest(plans.read(frozen)) != entry["planSha256"]:
            raise ValueError("Case plan changed between selection and execution")
        env["UCM_CASE_PLAN"] = str(frozen)
    entry["resources"] = preflight.inspect(row, name, env, folder, catalog)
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
        # The child died. A Ctrl-C delivered to the coordinator still stops the batch.
        entry.update(status="incomplete", error="Docker wrapper interrupted")
        return 2
    session = Path(index.read_text().strip()).resolve(strict=True)
    if session.parent != folder.parent or not session.name.startswith("daily-dsh."):
        raise ValueError("Unexpected session path")
    entry["session"] = str(session)
    entry["phase"] = "report-validation"
    evidence = collect(session, name, actual, row["manifest_lock"], row.get("profile"))
    if not actual:
        entry["frameworkCommit"] = verify_runtime(session, name, row)
        releases.verify_local(matrix.artifact(name, row), row["candidate"], session / evidence["runId"] / "output")
    entry.update(evidence)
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


def track_selection(folder, result):
    """Compare the selected manifest with the previous real batch, including failed attempts."""
    path = folder.parent / "last-selection.json"
    try:
        previous = document(path)
    except (ValueError, OSError):
        previous = {}
    current = {}
    for kind, item in result["candidates"].items():
        current[kind] = item["lock"]
        result["repositories"][kind]["sameAsPrevious"] = (
            previous[kind] == item["lock"] if kind in previous else None)
    save(path, current)


def validate_dsh(env):
    for key in ("UCM_DSH_API_KEY", "UCM_DSH_MODEL", "UCM_DSH_UPSTREAM"):
        if not env.get(key, "").strip():
            raise ValueError("Missing " + key)
    try:
        endpoint = urlsplit(env["UCM_DSH_UPSTREAM"])
        port = endpoint.port
    except ValueError:
        raise ValueError("Invalid DSH endpoint or port") from None
    if (endpoint.scheme not in ("http", "https") or not endpoint.hostname or port == 0
            or endpoint.username is not None or endpoint.password is not None
            or endpoint.query or endpoint.fragment or endpoint.path != "/v1/messages"):
        raise ValueError("Use an HTTP(S) DSH endpoint ending in /v1/messages without credentials")


def batch(config, folder, env, check=False):
    env = dict(env)
    result = {"batch": folder.name, "mode": "check" if check else "dsh",
              "status": "incomplete", "phase": "configuration", "started": time.time(), "cases": {}}
    if not check:
        result["host"] = service_context(env)
    target = folder / "summary.json"
    code = 2
    enabled = ()
    staging = None
    try:
        raw = config.read_bytes()
        cfg = plans.load(config, raw)
        policy = plans.rules()
        result["configurationSha256"] = plans.configuration_digest(cfg, raw, policy)
        enabled = matrix.enabled_cases(cfg)
        result["enabledCases"] = list(enabled)
        result["inactiveCases"] = sorted(set(matrix.catalog(cfg)) - set(enabled))
        result["missingReleaseCases"] = sorted(set(policy["scope"]) - set(enabled))
        result["artifacts"] = {}
        result["configured"] = sorted(set(enabled) & cfg["cases"].keys())
        for flag in ("UCM_AUTO_BUILD", "UCM_RC_PUBLISH"):
            if env.get(flag, "0") not in ("0", "1"):
                raise ValueError(f"Invalid {flag}")
        rows = {}
        for name in enabled:
            if name not in cfg["cases"]:
                reason = cfg.get("errors", {}).get(name, "Missing mandatory daily case")
                result["cases"][name] = blocked("configuration", reason)
                continue
            try:
                row = expand_case(cfg, name)
                plans.stage(folder / "plans" / name, cfg, name, row["profile"])
                result["artifacts"][name] = matrix.artifact(name, row)
                rows[name] = row
            except ERRORS as exc:
                result["cases"][name] = blocked("configuration", describe(exc))
        if (env.get("UCM_DAILY_INSECURE_DOWNLOADS", "0") != "0"
                or env.get("GIT_SSL_NO_VERIFY") or env.get("HARNESS_ALLOW_INSECURE_TLS") == "1"):
            raise ValueError("Verified HTTPS required")
        if not check:
            if env.get("UCM_NOTIFY_WHEN", "failure") not in ("off", "always", "failure"):
                raise ValueError("Invalid notification policy")
            if env.get("UCM_NOTIFY_WHEN") != "off" and not all(
                    env.get(k) for k in ("UCM_XIAOLUBAN_TOKEN", "UCM_XIAOLUBAN_RECEIVER")):
                result["notificationWarning"] = "Missing notification credentials"
            validate_dsh(env)
        for key in ("UCM_DAILY_WHEEL_BASE", "UCM_DAILY_MOONCAKE_BASE", "UCM_RELEASE_LOCK",
                    "UCM_STAGED_CANDIDATE"):
            env.pop(key, None)
        env["UCM_DAILY_MC_SHA"] = cfg.get("mooncake_sha", "")
        if not check and env.get("UCM_KEEP_DAYS"):
            from retention import expire
            result["phase"] = "retention"
            expire(folder.parent, int(env["UCM_KEEP_DAYS"]))
        result["phase"] = "release-selection"
        save(target, result)
        auto = not check and env.get("UCM_AUTO_BUILD") == "1"
        kinds = set(result["artifacts"].values())
        if kinds:
            result.update(delivery.resolve(
                kinds, env["UCM_DAILY_MC_SHA"], auto=auto, archive=folder.parent,
                credential=env.get("UCM_BUILD_TOKEN_FILE"),
                seconds=cfg.get("build_wait_seconds", 3000)))
            env["UCM_DAILY_SDK_SHA"] = result["source"]
            if not check:
                track_selection(folder, result)
                result["phase"] = "candidate-download"
                save(target, result)
                staging = tempfile.TemporaryDirectory(dir=folder, prefix="inputs.")
                for kind in sorted(kinds & result["candidates"].keys()):
                    item = result["candidates"][kind]
                    repo = result["repositories"][kind]
                    try:
                        releases.stage(kind, item, Path(staging.name) / kind,
                                       result["source"], env["UCM_DAILY_MC_SHA"])
                        repo["download"] = "verified"
                    except ERRORS as exc:
                        repo.update(status="incomplete", phase="download", error=delivery.problem(exc))
                        del result["candidates"][kind]
        ready = {}
        catalog = images.Catalog()
        for name, row in rows.items():
            kind = result["artifacts"][name]
            item = result["candidates"].get(kind)
            if not item:
                issue = result["repositories"][kind]
                entry = blocked("release-" + issue["phase"], issue["error"])
                if check:
                    # An unpublished candidate should not conceal an image/model setup issue.
                    try:
                        entry["resources"] = preflight.inspect(row, name, env, folder, catalog)
                    except ERRORS as exc:
                        entry["resourceError"] = describe(exc)
                result["cases"][name] = entry
                continue
            row["manifest_lock"] = item["lock"]
            row["candidate"] = item
            env["UCM_DAILY_" + kind.upper() + "_BASE"] = item["base"]
            ready[name] = row
        result["phase"] = "cases"
        save(target, result)

        def run(name, cmd, child):
            entry = result["cases"][name] = dict(status="incomplete", phase="preflight")
            save(target, result)
            try:
                if not check:
                    child["UCM_STAGED_CANDIDATE"] = str(Path(staging.name) / result["artifacts"][name])
                rc = execute(name, rows[name], cmd, child, folder, entry, check, catalog)
            except ERRORS as exc:
                entry["status"] = "incomplete"
                entry["error"] = describe(exc)
                rc = 2
            if not check and "invocationId" in result["host"] and entry.get("runId"):
                entry["release"] = preflight.release_state(entry["runId"], rows[name])
            entry["exitCode"] = rc
            save(target, result)
            return rc

        child_env = {k: v for k, v in env.items() if k not in ("UCM_BUILD_TOKEN_FILE", "UCM_RC_TOKEN_FILE")}
        code = matrix.submit(ready, child_env, runner=run) if ready else 2
        if code != 3 and (set(result["cases"]) != set(enabled) or set(ready) != set(enabled)):
            code = 2
        result["status"] = {0: "ready" if check else "passed", 1: "failed",
                            2: "incomplete", 3: "workflow_error"}[code]
        result["caseStatus"] = result["status"]
        if not check:
            result["phase"] = "rc-gate"
            save(target, result)
            if result["missingReleaseCases"]:
                result["rc"] = dict(status="not-applicable", reason="partial-scope",
                                    required=policy["wheel_required"])
            else:
                result["rc"] = promotion.evaluate(folder, result, env, policy)
            if result["rc"]["status"] in {"error", "blocked"} and code == 0:
                code, result["status"] = 2, "incomplete"
        result["phase"] = "finished"
    except ERRORS as exc:
        code = 2
        result["error"] = describe(exc)
        result["status"] = "incomplete"
        if not check:
            for name in enabled:
                result["cases"].setdefault(name, blocked(result["phase"], result["error"]))
        print("Batch error:", result["error"], file=sys.stderr)
    finally:
        if staging is not None:
            try:
                staging.cleanup()
            except OSError:
                result["cleanupWarning"] = "Could not remove temporary input directory"
        result.update(exitCode=code, finished=time.time())
        save(target, result)
    return code


def notify(folder, code, env):
    when = env.get("UCM_NOTIFY_WHEN", "failure")
    if when not in ("failure", "always") or (when == "failure" and code == 0):
        return "disabled" if when == "off" else "not-required"
    (folder / "run-id").write_text(folder.name)
    (folder / "mode").write_text("dsh")
    (folder / "exit-code").write_text(str(code))
    env = {k: v for k, v in env.items() if not k.startswith("UCM_") or k.startswith("UCM_XIAOLUBAN_")}
    with (folder / "notification.log").open("w") as log:
        sent = subprocess.run([sys.executable, str(Path(__file__).with_name("notify.py")), str(folder)],
                              env=env, stdout=log, stderr=subprocess.STDOUT, timeout=35)
    receipt = folder / "notification.json"
    if sent.returncode == 0 and receipt.is_file() and document(receipt)["state"] == "confirmed":
        return "confirmed"
    return "unknown"


def finish_delivery(folder, code, env):
    """Preserve the case verdict. A missing required receipt fails the service separately."""
    path = folder / "summary.json"
    report = document(path)
    report["notification"] = {"state": "pending", "policy": env.get("UCM_NOTIFY_WHEN", "failure")}
    save(path, report)
    try:
        state = notify(folder, code, env)
    except ERRORS:
        state = "unknown"
    report["notification"]["state"] = state
    report["serviceExitCode"] = code or (2 if state == "unknown" else 0)
    report["deliveryFinished"] = time.time()
    save(path, report)
    print(f"DAILY_STATUS={report['status']} NOTIFICATION={state} SERVICE_EXIT={report['serviceExitCode']}")
    return report["serviceExitCode"]


def describe_check(folder, env):
    """Show operators the next blocking phase without exposing keys or signed download URLs."""
    report = document(folder / "summary.json")
    for name, entry in report["cases"].items():
        phase, status = entry["phase"], entry["status"]
        print(f"{name} CHECK={status} PHASE={phase}")
        if phase == "release-build-required":
            kind = report.get("artifacts", {}).get(name) or matrix.artifact(name)
            repo = report["repositories"][kind]
            print(f"上游提交 {report['source']}，缺少匹配候选包，计划版本 {repo['version']}")
            print("预检不写 GitHub。" + ("正式服务可按授权触发出包。"
                  if env.get("UCM_AUTO_BUILD") == "1" else "当前未启用自动出包。"))
        if entry.get("resourceError"):
            print("资源检查也未通过，请核对报告中的 resourceError。")
        if entry.get("resources"):
            data = entry["resources"]
            print(f"IMAGE={data['image']} MODEL={data['model']} TP={data['tpSize']}")
    print(f"CHECK_RESULT={report['status']} 预检不计入正式验收。")


def preview(config):
    raw = config.read_bytes()
    cfg = plans.load(config, raw)
    selected = matrix.enabled_cases(cfg)
    overview = dict(mode="dsh", enabledCases=list(selected), cases={},
                    configurationSha256=plans.configuration_digest(cfg, raw),
                    missingReleaseCases=sorted(set(plans.rules()["scope"]) - set(selected)))
    errors = {}
    for name in matrix.catalog(cfg):
        try:
            if name in cfg.get("errors", {}):
                raise ValueError(cfg["errors"][name])
            row = cfg["cases"][name]
            profile = row.get("profile") or plans.definition(name)
            overview["cases"][name] = dict(
                enabled=name in selected, image=row["image"], model=row["model"],
                devices=row.get("devices", cfg["defaults"]["devices"]),
                variant=row.get("variant", "default"), scenario=profile["scenario"],
                dataset=profile["dataset"], backend=profile["backend"],
                connector=profile["connector"], engine=profile["engine"], layerwise=profile["layerwise"],
                artifact=matrix.artifact(name, row), steps=[s["id"] for s in profile["workflow"]],
                checks={p: sorted(required_checks(name, p, profile)) for p in phases(profile)},
                minimumDeltas=profile.get("minimum_deltas", {}), planSha256=plans.digest(profile))
        except ERRORS as exc:
            errors[name] = describe(exc)
    overview["errors"] = errors
    print(json.dumps(overview, indent=2, ensure_ascii=False))
    return 2 if errors else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path, nargs="?", default=plans.DEFAULT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--plan", action="store_true", help="Inspect the suite offline, without Docker or credentials")
    args = parser.parse_args()
    if args.plan:
        try:
            return preview(args.config)
        except ERRORS as exc:
            print("Invalid plan:", describe(exc), file=sys.stderr)
            return 2
    import fcntl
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
        if args.check:
            describe_check(folder, env)
            return code
        return finish_delivery(folder, code, env)


if __name__ == "__main__":
    sys.exit(main())
