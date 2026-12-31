"""Linux Docker batch controller. Each batch uses its configured workflow controller."""
import workspace
import argparse
from dataclasses import replace
import hashlib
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
from batch_record import ERRORS, blocked, describe, save
import batch_cases
import batch_inputs
import input_policy
import candidate_inputs
import nightly_wheel
import nightly_contract
import artifact_mirror
import artifact_sources
import artifact_specs
import connector_adapters
import run_options
import trial_budget
from candidates import read_token
import images
import matrix
from assembly import ExecutionInstance, expand_case
import promotion
import releases
from evidence import decision_failure, document, service_context, verify_decisions
from case_evidence import verify_run, verify_engine_args, verify_store
from report_checks import resolved_profile
import preflight
import public_downloads
import host_paths
import notification_channels as channels
from scheduler_evidence import TIMER, final_line
import execution_archive
from case_config import resolve as resolve_case
from criteria import phases, required_checks
import plans
import checkpoints
import npu_policy
import runtime_limits
import progress

DRILL_REASON = "Daily preflight failure drill"


def collect(session, name, rc, lock, profile=None, *, mode="dsh", resources=None):
    record = document(session / "daily-result.json")
    run = (session / "run-id").read_text().strip()
    if (not re.fullmatch("[a-f0-9-]{36}", run) or record["runId"] != run
            or record["mode"] != mode or record["exitCode"] != rc
            or (session / "mode").read_text().strip() != mode
            or int((session / "exit-code").read_text()) != rc):
        raise ValueError(f"Invalid {mode} session report")
    if rc != 0 and (record["status"] not in {"failed", "incomplete", "workflow_error"}
                    or (record["status"] == "failed" and rc != 1)
                    or (record["status"] == "workflow_error" and rc != 3)):
        raise ValueError("Conflicting workflow result")
    verified = {}
    partial = (rc in (1, 2) and mode == "script" and (profile or {}).get("performance", {}).get("version") == 2
               and (session / run / "result.json").is_file()
               and document(session / run / "result.json")["steps"].get("start", {}).get("state") == "succeeded")
    if rc == 0 or partial:
        profile = profile or plans.definition(name)
        kind = plans.ARTIFACT[profile["connector"]]
        output = session / run / "output"
        manifest = (output / (kind + "-result.json")).read_bytes()
        actual = plans.read(session / "case.json")
        if ((not partial and (record["status"] != "passed" or record["phase"] != "passed"))
                or hashlib.sha256(manifest).hexdigest() != lock
                or actual["id"] != name):
            raise ValueError("Candidate or case does not match batch")
        verified = verify_run(session / run, name, resolved_profile(session, profile, actual, resources), mode, resources,
                              partial_code=rc)
    return dict(runId=run, status=record["status"], phase=record["phase"], **verified,
                report=str(session / "daily-result.json"))


def verify_runtime(session, name, row, resources=None):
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
    if (resources and "modelConfigSha256" in resources
            and resources["modelConfigSha256"] != expected["model_config_sha256"]):
        raise ValueError("Model config.json changed after preflight")
    if resources is not None:
        checkpoints.verify_host(row.get("profile") or {}, expected, resources)
    expected["model_path"] = "/models/daily"
    actual = plans.read(session / "case.json")
    npu_policy.verify_host_limits(expected, actual, resources or {})
    if "min_shm_gib" in expected.get("host_limits", {}):
        expected["shm_capacity_bytes"] = actual["shm_capacity_bytes"]
    if plans.digest(actual) != plans.digest(expected):
        raise ValueError("Running model profile differs from the selected case")
    run = session / (session / "run-id").read_text().strip()
    verify_engine_args(run, expected)
    verify_store(run, expected)
    return framework


def test_issue_message(issues):
    return " / ".join(f"{key} 未完成，{why}" for key, why in issues.items())


def execute(name, row, cmd, env, folder, entry, check, catalog=None):
    issues = row.get("profile", {}).get("test_issues")
    if issues:
        entry["testIssues"] = issues
    if row.get("profile"):
        frozen = folder / "plans" / name / "case.json"
        entry["planSha256"] = plans.digest(row["profile"])
        plans.verify_snapshot(folder, name, entry["planSha256"])
        env["UCM_CASE_PLAN"] = str(frozen)
    if not check or "resources" not in entry:
        # A remote build/download or an earlier case can take long enough for host resources to change.
        entry["resources"] = preflight.inspect(row, name, env, folder, catalog)
    if check:
        if issues:
            entry.update(phase="configuration", status="incomplete", error=test_issue_message(issues))
            return 2
        entry["status"] = "ready"
        return 0
    entry["phase"] = "docker"
    index = workspace.index(folder, name)
    if workspace.dated(folder):
        env["UCM_DAILY_ARCHIVE"] = str(workspace.case_folder(folder, name) / "work")
    for key in channels.HOST_ONLY:
        env.pop(key, None)
    mode = plans.execution_mode(row)
    env.update(UCM_SESSION_INDEX=str(index), UCM_NOTIFY_WHEN="off", UCM_BATCH_MODE=mode)
    with progress.monitor(name, index, mode):
        actual = subprocess.run(cmd, env=env).returncode
    entry["processExit"] = actual
    if actual < 0 or actual in (130, 143):
        # The child died. A Ctrl-C delivered to the coordinator still stops the batch.
        entry.update(status="incomplete", error="Docker wrapper interrupted")
        return 2
    run = progress.identify(index, mode)
    if not run:
        raise ValueError("Unexpected session path")
    session = run.parent
    entry["session"] = str(session)
    entry["phase"] = "report-validation"
    try:
        evidence = collect(session, name, actual, row["manifest_lock"], row.get("profile"), mode=mode,
                           resources=entry["resources"])
    except Exception as exc:
        if actual:
            state = progress.object_at(run / "result.json") or progress.object_at(run / "state.json")
            steps = state.get("steps", {}) if isinstance(state, dict) else {}
            workflow = row.get("profile", {}).get("workflow", [])
            for step in workflow:
                label = step["id"]
                detail = steps.get(label) if isinstance(steps, dict) else None
                if isinstance(detail, dict) and detail.get("state") in ("failed", "incomplete", "workflow_error"):
                    entry.update(phase=label, error=f"{label} 未通过，报告不完整",
                                 stepExitCode=detail.get("exitCode"), status="incomplete")
                    batch_cases.secondary(entry, "report-validation", describe(exc))
                    return 2
        raise
    if not actual or "passed" in evidence.get("testStatus", {}).values():
        entry["frameworkCommit"] = verify_runtime(session, name, row, entry.get("resources"))
        releases.verify_local(matrix.artifact(name, row), row["candidate"],
                              session / evidence["runId"] / "output", installed=True)
    entry.update(evidence)
    if issues and not actual:
        # The actual workflow succeeded. An enabled but unavailable component
        # still makes the case incomplete, without losing the workflow receipt.
        entry.update(workflowStatus=entry["status"], phase="configuration",
                     status="incomplete", error=test_issue_message(issues))
        return 2
    if actual:
        if actual == 124:
            entry["error"] = "Workflow timeout"
        detail = session / entry["runId"] / "result.json"
        if detail.is_file():
            result = document(detail)
            if result.get("orchestratorError"):
                entry["phase"] = "orchestration"
                entry["error"] = (decision_failure(session, detail.parent, result["orchestratorError"])
                                  if mode == "dsh" else "Script workflow execution failed")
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
    path = workspace.archive_root(folder) / "last-selection.json"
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


def environment_issues(env, *, check_credentials=True, mode="dsh", check_notification=True):
    issues = []
    file = host_paths.ENV_FILE
    if mode == "dsh":
        for field in ("UCM_DSH_API_KEY", "UCM_DSH_MODEL", "UCM_DSH_UPSTREAM"):
            if not env.get(field, "").strip():
                issues.append(f"请在 {file} 填写 {field}")
    if mode == "dsh" and env.get("UCM_DSH_UPSTREAM", "").strip():
        try:
            validate_dsh(dict(env, UCM_DSH_API_KEY="present", UCM_DSH_MODEL="present"))
        except ValueError:
            issues.append(f"请修改 {file} 的 UCM_DSH_UPSTREAM，填写以 /v1/messages 结尾且不含凭据的 HTTP(S) 地址")
    issues.extend(channels.issues(env, file, credentials=check_notification))
    try:
        host_paths.check_ca(env)
    except host_paths.Problems as exc:
        issues.extend(exc.issues)
    for switch, key in (("UCM_AUTO_BUILD", "UCM_BUILD_TOKEN_FILE"), ("UCM_RC_PUBLISH", "UCM_RC_TOKEN_FILE")):
        if env.get(switch, "0") not in ("0", "1"):
            issues.append(f"请修改 {file} 的 {switch}，仅支持 0 或 1")
        elif check_credentials and env.get(switch) == "1":
            try:
                read_token(env.get(key))
            except (ValueError, OSError):
                issues.append(f"请在 {file} 的 {key} 指定可读、非空、权限 0600 的凭据文件，或关闭 {switch}")
    if env.get("UCM_KEEP_DAYS") and not re.fullmatch("[1-9][0-9]{0,5}", env["UCM_KEEP_DAYS"]):
        issues.append(f"请在 {file} 的 UCM_KEEP_DAYS 填写正整数或删除该项")
    return issues


def print_issues(report):
    for issue in report.get("issues", []):
        print(f"  - {issue}", file=sys.stderr)
    for name, entry in report["cases"].items():
        for issue in entry.get("issues", []):
            print(f"  - {name} {issue}", file=sys.stderr)
        phase = entry["phase"]
        missing_detail = phase == "preflight" and not entry.get("issues")
        if (phase == "configuration" or phase.startswith("release-") or missing_detail) and (
                "error" in entry and not report.get("error")):
            print(f"  - {name} {entry['error']}", file=sys.stderr)


def batch_limits(rows, cfg):
    return runtime_limits.batch(rows, cfg.get("build_wait_seconds", 3000),
                                plans.ROOT / "deploy/daily/kvclient-daily.service")


def site_options(options, config, raw, env):
    """Use the same trial identity for preview, workspace, clock and execution."""
    selected = plans.profile_set(plans.read(config, raw))
    if selected and selected["trial_only"]:
        options = replace(options, trial_site=True)
    return options.site_selection(env)


def clock_sample(options, env, check, github):
    started = time.time()
    if github:
        if not (options.shared and (options.cases or options.group) and not (options.local or options.version)):
            raise ValueError("GitHub 取包日仅适用于共享单用例或多用例 Nightly 试跑")
        try:
            return workspace.Clock(started, nightly_wheel.trial_timestamp(env), "github")
        except ERRORS as exc:
            # Other providers do not depend on this timestamp. Never select a Wheel with an unverified day.
            return workspace.Clock(started, started, "host", describe(exc))
    sample = started if check or options.trial else workspace.scheduled_sample(service_context(env), started)
    return workspace.Clock(started, sample, "host" if sample == started else "beijing-clock")


def batch(config, folder, env, check=False, *, probe_connections=False, shared=False,
          replay_wheel=None, options=None, trial_github_clock=False, clock=None, raw=None):
    options = options or run_options.Selection(shared=shared, version=replay_wheel or "", wheel_only=bool(replay_wheel))
    env = dict(env)
    if options.perf:
        env.update(UCM_AUTO_BUILD="0", UCM_RC_PUBLISH="0", UCM_NOTIFY_WHEN="off",
                   UCM_KEEP_DAYS="", UCM_DAILY_NIGHTLY_DISPATCH="0")
    result = {"batch": workspace.batch_id(folder), "mode": "check" if check else "unknown",
              "status": "incomplete", "phase": "configuration", "started": time.time(), "cases": {}}
    if not check:
        result["host"] = service_context(env)
    target = folder / "summary.json"
    code = 2
    enabled = ()
    if options.perf:
        result.update(trial=True, performance=options.perf)
    staging = None
    preparation_started = time.monotonic()
    try:
        raw = config.read_bytes() if raw is None else raw
        if options.all_cases and not check:
            raise ValueError("--all 仅用于预览和预检，不允许直接执行全部用例")
        options = site_options(options, config, raw, env)
        result.update(trial=options.trial, selection=options.describe())
        if options.trial_site:
            result["trialOnly"] = True
            if result.get("host", {}).get("triggerUnit"):
                raise ValueError("试跑配置不能用作正式定时任务")
            env.update(UCM_NOTIFY_WHEN="off", UCM_DAILY_NIGHTLY_DISPATCH="0",
                       UCM_AUTO_BUILD="0", UCM_RC_PUBLISH="0", UCM_KEEP_DAYS="")
        if options.group:
            result["trialGroup"] = options.group
        cfg = options.configure(config, raw, tolerant=True)
        if cfg.get("disabledTests"):
            result["disabledTests"] = cfg["disabledTests"]
        if "profile_set" in cfg:
            result["profileSet"] = cfg["profile_set"]
        use_nightly = input_policy.nightly(cfg, env, options)
        if trial_github_clock and not use_nightly:
            raise ValueError("GitHub 取包日仅适用于共享单用例或多用例 Nightly 试跑")
        clock = clock or clock_sample(options, env, check, trial_github_clock)
        result.update(started=clock.started, businessDate=clock.describe()["businessDate"],
                      triggerKind=workspace.trigger(check, options, result.get("host", {})))
        selection_time = clock.epoch
        if clock.source != "host":
            result["selectionClock"] = {"source": clock.source, "epoch": selection_time}
        if trial_github_clock and not clock.error:
            print("TRIAL_NIGHTLY_DATE=" + result["businessDate"] + " CLOCK=github", flush=True)
        if use_nightly:
            result["artifactProvider"] = "nightly"
            result["selection"] = dict(source="nightly", businessDate=result["businessDate"])
        mode = plans.execution_mode(cfg)
        if check:
            result["executionMode"] = mode
        else:
            result["mode"] = mode
        print(f"DAILY_MODE={mode}", flush=True)
        result["exclusive"] = cfg["defaults"].get("exclusive", True)
        if not result["exclusive"]:
            print("NPU_POLICY=shared 共享联调，不用于正式验收和 RC 放行。", flush=True)
        if options.trial:
            if env.get("UCM_AUTO_BUILD", "0") != "0" or env.get("UCM_RC_PUBLISH", "0") != "0":
                raise ValueError("单次联调仅支持只读模式，请关闭自动构建和 RC 发布")
            env.pop("UCM_KEEP_DAYS", None)
            if options.version and all(matrix.artifact(n, cfg["cases"][n]) == "wheel"
                                       for n in matrix.enabled_cases(cfg) if n in cfg["cases"]):
                result["replayWheel"] = options.version
                print(f"固定 Wheel {options.version}，本轮不追踪最新源码，不参与 RC 放行。", flush=True)
        enabled = matrix.enabled_cases(cfg)
        result.update(plans.identities(cfg, raw), environment=cfg.get('environment', 'legacy'),
                      **promotion.policy_snapshot(enabled))
        if result.get("releasePolicyError"):
            print("RC 放行规则不可用，继续用例验证。" + result["releasePolicyError"], file=sys.stderr)
        if "assignment" in cfg:
            result["assignment"] = cfg["assignment"]
        result["enabledCases"] = list(enabled)
        result["scheduledCases"] = cfg.get("scheduled_cases", list(enabled))
        result["inactiveCases"] = sorted(set(matrix.catalog(cfg)) - set(enabled))
        result["artifacts"] = {}
        result["artifactPolicies"] = {}
        result["executionPolicy"] = cfg.get("execution_order", "ready")
        result["executionOrder"] = []
        result["configured"] = sorted(set(enabled) & cfg["cases"].keys())
        if not check and env.get("TRIGGER_UNIT") == TIMER and not workspace.fresh_timer(result["host"], clock.started):
            raise ValueError("定时调用 ID 无效或触发时间不在启动前 300 秒内，未取包或补包")
        if not check and env.get("UCM_DAILY_DRILL") == "1":
            # Exercise the real failure path without probing hardware or calling external services.
            result["drill"] = "preflight"
            raise ValueError(DRILL_REASON)
        rows = {}
        for name in enabled:
            if name not in cfg["cases"]:
                reason = cfg.get("errors", {}).get(name, "Missing mandatory daily case")
                result["cases"][name] = blocked("configuration", f"{config} · {name} · {reason}")
                continue
            try:
                if workspace.dated(folder):
                    workspace.prepare_case(folder, name)
                kind = matrix.artifact(name, cfg["cases"][name])
                policies = result["artifactPolicies"]
                if kind not in policies:
                    policies[kind] = input_policy.resolve(kind, cfg, env, options)
                instance = ExecutionInstance.assemble(cfg, name, config, env, diagnose=check, policy=policies[kind])
                instance.freeze(folder, cfg, result)
                rows[name] = instance.row
            except Exception as exc:
                result["cases"][name] = blocked("configuration", f"{config} · {name} · {describe(exc)}")
        result["budget"] = batch_limits(rows, cfg)
        mirror = "" if options.local else artifact_mirror.configured(env)
        result["artifactProvider"] = input_policy.provider(result["artifactPolicies"]) if result["artifactPolicies"] else "unavailable"
        if result["artifactProvider"] in ("mixed", "release"):
            result["selection"] = dict(source=result["artifactProvider"], businessDate=result["businessDate"])
        if options.local:
            pins, pin_errors = {}, {}
        else:
            pins, pin_errors = public_downloads.for_batch(env, result["artifacts"].values())
        for name, kind in result["artifacts"].items():
            if kind in pin_errors:
                result["cases"][name] = blocked("configuration", pin_errors[kind])
                rows.pop(name, None)
        result["downloadTlsVerified"] = not (pins or pin_errors or options.local)
        if pins or pin_errors:
            print("公开 GitHub 取包跳过证书校验，按站点可信清单摘要核对。该批次不用于 RC 发布。", flush=True)
        problems = environment_issues(env, check_credentials=check, mode=mode, check_notification=check)
        if problems:
            result["issues"] = problems
            if not check:
                if mode == "dsh":
                    validate_dsh(env)
                raise ValueError(f"请检查 {host_paths.ENV_FILE}，共有 {len(problems)} 项配置异常")
        for key in (*(item.base for item in artifact_specs.ARTIFACTS.values()), "UCM_RELEASE_LOCK", "UCM_STAGED_CANDIDATE"):
            env.pop(key, None)
        env["UCM_DAILY_MC_SHA"] = cfg.get("mooncake_sha", "")
        if not check and env.get("UCM_KEEP_DAYS"):
            from retention import expire
            result["phase"] = "retention"
            expire(workspace.archive_root(folder), int(env["UCM_KEEP_DAYS"]))
        result["phase"] = "preflight"
        save(target, result)
        catalog = images.Catalog(require_performance=check)
        available = {}
        for name, row in rows.items():
            try:
                available[name] = preflight.inspect(row, name, env, folder, catalog)
            except Exception as exc:
                entry = result["cases"][name] = blocked("preflight", describe(exc))
                entry["resourceError"] = entry["error"]
                entry["issues"] = getattr(exc, "issues", [entry["error"]])
        if check and probe_connections and not problems and available:
            try:
                host_paths.check_connections(env, mode=mode)
            except host_paths.Problems as exc:
                problems = result["issues"] = exc.issues
        if problems:
            for name, resources in available.items():
                result["cases"][name] = dict(blocked("configuration", "站点配置未通过"), resources=resources)
            raise ValueError(f"请检查 {host_paths.ENV_FILE}，共有 {len(problems)} 项配置异常")
        result["phase"] = "release-selection"
        save(target, result)
        if not check and available:
            staging = tempfile.TemporaryDirectory(dir=folder, prefix="inputs.")
        inputs = batch_inputs.Preparation(cfg, options, env, check, folder, staging, pins, mirror, clock,
                                          result["triggerKind"] == "daily",
                                          preparation_started + cfg.get("build_wait_seconds", 3000))
        batches = inputs.ready(result, available)
        try:
            for consumers in batches:
                batch_cases.run(folder, result, rows, consumers, catalog, check, staging, env, execute, mode)
        finally:
            batches.close()
        if workspace.dated(folder):
            execution_archive.write_reports(folder, result, save)
        code = batch_cases.aggregate(result, check)
        if not check and not options.trial and result["candidates"]:
            track_selection(folder, result)
        if not check:
            result["phase"] = "archive"
            if not execution_archive.record(folder, result, save):
                raise ValueError("无法写入或复核执行归档 execution.json")
            result["phase"] = "rc-gate"
            save(target, result)
            result["rc"] = promotion.decide(folder, result, env, result.get("releasePolicy"))
            if result["rc"]["status"] in {"error", "blocked"} and code == 0:
                code, result["status"] = 2, "incomplete"
        result["phase"] = "finished"
    except Exception as exc:
        code = 2
        result["error"] = describe(exc)
        result["status"] = "incomplete"
        for name in enabled:
            result["cases"].setdefault(name, blocked(result["phase"], result["error"]))
        print(f"批次未完成，阶段 {result['phase']}，{result['error']}", file=sys.stderr)
    finally:
        if staging is not None:
            try:
                staging.cleanup()
            except OSError:
                result["cleanupWarning"] = "Could not remove temporary input directory"
        result.update(exitCode=code, finished=time.time())
        if workspace.dated(folder) and "caseReports" not in result and "artifactPolicies" in result:
            execution_archive.write_reports(folder, result, save)
        if not check and "archiveStatus" not in result:
            execution_archive.record(folder, result, save)
        save(target, result)
        print_issues(result)
    return code


def notify(folder, code, env):
    when = env.get("UCM_NOTIFY_WHEN", "failure")
    if when not in ("failure", "always") or (when == "failure" and code == 0):
        return "disabled" if when == "off" else "not-required"
    (folder / "run-id").write_text(workspace.batch_id(folder))
    (folder / "exit-code").write_text(str(code))
    env = channels.environment(env)
    with (folder / "notification.log").open("w") as log:
        sent = subprocess.run([sys.executable, str(Path(__file__).with_name("notify.py")), str(folder)],
                              env=env, stdout=log, stderr=subprocess.STDOUT, timeout=35)
    receipt = folder / "notification.json"
    if sent.returncode == 0 and receipt.is_file():
        saved = document(receipt)
        if (saved.get("channel", channels.DEFAULT) == channels.name(env)
                and saved.get("state") == channels.channel(env).delivered):
            return saved["state"]
    return "unknown"


def finish_delivery(folder, code, env):
    """Preserve the case verdict. A missing required receipt fails the service separately."""
    path = folder / "summary.json"
    report = document(path)
    if "performance" in report or report.get("trialOnly"):
        env = dict(env, UCM_NOTIFY_WHEN="off")
    report["notificationChannel"] = channels.name(env)
    report["notification"] = {"state": "pending", "policy": env.get("UCM_NOTIFY_WHEN", "failure")}
    save(path, report)
    try:
        state = "disabled" if "performance" in report else notify(folder, code, env)
    except ERRORS:
        state = "unknown"
    report["notification"]["state"] = state
    report["serviceExitCode"] = code or (2 if state == "unknown" else 0)
    report["deliveryFinished"] = time.time()
    save(path, report)
    print(final_line(report))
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
            source = report.get("sources", {}).get(kind, report.get("source", "-"))
            print(f"上游提交 {source}，缺少匹配候选包，计划版本 {repo['version']}")
            print("预检不写 GitHub。" + ("正式服务可按授权触发出包。"
                  if env.get("UCM_AUTO_BUILD") == "1" else "当前未启用自动出包。"))
        if entry.get("resources"):
            data = entry["resources"]
            dp = f"DP={data['dpSize']} " if data.get("dpSize", 1) > 1 else ""
            print(f"IMAGE={data['image']} MODEL={data['model']} TP={data['tpSize']} {dp}"
                  f"VARIANT={data.get('modelVariant', 'default')}")
            if data.get("modelPath"):
                print(f"模型路径 {data['modelPath']}，权重 {data['weightBytes'] / 2**30:.2f} GiB")
    if report.get("trial") and report.get("scheduledCases"):
        print("本次仅检查所选用例。每日清单保持为 " + ", ".join(report["scheduledCases"]))
    print(f"CHECK_RESULT={report['status']} 预检不计入正式验收。")


def preview(config, *, shared=False, options=None, env=None):
    raw = config.read_bytes()
    env = env or {}
    options = site_options(options or run_options.Selection(shared=shared), config, raw, env)
    cfg = options.configure(config, raw, tolerant=True)
    selected = matrix.enabled_cases(cfg)
    layout = workspace.resolved(env, cfg.get("workspace"))
    for path in (layout.work, layout.archive):
        workspace.absolute(str(path))
        if not workspace.safe(path):
            raise ValueError("工作目录不能经过符号链接")
    overview = dict(workspace=layout.describe(), environment=cfg.get("environment", "legacy"), trial=options.trial, selection=options.describe(), mode=plans.execution_mode(cfg),
                    scheduledCases=cfg.get("scheduled_cases", list(selected)), enabledCases=list(selected), cases={},
                    **plans.identities(cfg, raw), **promotion.policy_snapshot(selected))
    if cfg.get("disabledTests"):
        overview["disabledTests"] = cfg["disabledTests"]
    overview["executionPolicy"] = cfg.get("execution_order", "ready")
    if "profile_set" in cfg:
        overview["profileSet"] = cfg["profile_set"]
    overview["artifactPolicies"] = {}
    if input_policy.nightly(cfg, env, options):
        overview["selection"] = dict(source="nightly", businessDate=nightly_contract.business_date(time.time()))
    if "assignment" in cfg:
        overview["assignment"] = cfg["assignment"]
    if options.group:
        overview["trialGroup"] = options.group
    if options.perf:
        overview["performance"] = cfg["performance"]
    errors, valid_rows = {}, {}
    for name in matrix.catalog(cfg):
        if name in cfg.get("disabledTests", ()):
            overview["cases"][name] = dict(enabled=False, scheduled=False, disabled=True)
            continue
        try:
            if name in cfg.get("errors", {}):
                raise ValueError(cfg["errors"][name])
            row = cfg["cases"][name]
            profile = row.get("profile") or plans.definition(name)
            try:
                image_id, _ = images.pinned_spec(cfg["images"][row["image"]])
            except (KeyError, TypeError, ValueError):
                image_id = None
            kind = matrix.artifact(name, row)
            artifact_sources.spec(kind)
            if name in selected:
                overview["artifactPolicies"][kind] = input_policy.resolve(kind, cfg, env, options)
            overview["cases"][name] = dict(
                enabled=name in selected, scheduled=name in overview["scheduledCases"],
                image=row["image"], imagePinConfigured=image_id is not None, imageId=image_id,
                imageRecipe=profile.get("image_recipe"), resourceProfile=row.get("resource_profile_source"),
                weightFormat=profile.get("weight_format"), evidenceCollector=connector_adapters.contract(profile).collector,
                model=row["model"], checkpoint=profile.get("checkpoint", {}), modelType=profile["model_type"],
                transferMode=profile.get("transfer_mode", "layerwise" if profile["layerwise"] else "block"),
                devices=row.get("devices", cfg["defaults"]["devices"]),
                tpSize=profile.get("tensor_parallel_size", len(row.get("devices", cfg["defaults"]["devices"]).split(","))),
                dpSize=profile.get("data_parallel_size", 1), expertParallel=profile.get("expert_parallel"),
                shmSize=row.get("shm_size", cfg["defaults"].get("shm_size")),
                baseImage=profile.get("base_image"), kvNamespaces=profile.get("kv_ns_ids"),
                exclusive=cfg["defaults"].get("exclusive", True),
                minFreeHBMmb=row.get("min_free_hbm_mb", cfg["defaults"]["min_free_hbm_mb"]),
                launchEnv=row.get("launch_env", {}), launchEnvSource=row.get("launch_env_source", {}),
                modelSource=row.get("model_source", "legacy"),
                limits=runtime_limits.describe({**cfg["defaults"], **row}),
                engineMemoryArgs=npu_policy.arguments(profile), engineOptions=profile.get("engine_options", {}),
                sharedHbmReserveGiB=trial_budget.reserve_gib({**cfg["defaults"], **row, "profile": profile}, env),
                cardModel=cfg["defaults"].get("card_model"), cardFamily=cfg["defaults"].get("card_family"),
                variant=row.get("variant", "default"), scenario=profile["scenario"],
                dataset=profile["dataset"], backend=profile["backend"],
                connector=profile["connector"], engine=profile["engine"], layerwise=profile["layerwise"],
                artifact=matrix.artifact(name, row), steps=[s["id"] for s in profile["workflow"]],
                checks={p: sorted(required_checks(name, p, profile)) for p in phases(profile)},
                minimumDeltas=profile.get("minimum_deltas", {}), planSha256=plans.digest(profile))
            for field, label in (("min_host_available_gib", "minHostAvailableGiB"), ("min_shm_gib", "minShmGiB")):
                if field in profile.get("host_limits", {}):
                    overview["cases"][name][label] = profile["host_limits"][field]
            if "performance" in profile:
                overview["cases"][name]["performance"] = profile["performance"]
                overview["cases"][name]["engineMaxNumSeqs"] = profile["max_num_seqs"]
            if name in selected:
                valid_rows[name] = {**cfg["defaults"], **row}
            if profile.get("test_issues"):
                overview["cases"][name]["testIssues"] = profile["test_issues"]
                errors[name] = test_issue_message(profile["test_issues"])
        except Exception as exc:
            errors[name] = describe(exc)
    if overview["artifactPolicies"]:
        overview["artifactProvider"] = input_policy.provider(overview["artifactPolicies"])
        if overview["artifactProvider"] in ("mixed", "release"):
            overview["selection"] = dict(source=overview["artifactProvider"],
                                         businessDate=nightly_contract.business_date(time.time()))
    overview["budget"] = batch_limits(valid_rows, cfg)
    overview["errors"] = {k: v for k, v in errors.items() if k in selected}
    overview["inactiveErrors"] = {k: v for k, v in errors.items() if k not in selected}
    print(json.dumps(overview, indent=2, ensure_ascii=False))
    return 2 if overview["errors"] else 0


def main(argv=None, *, verify_completed=False):
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path, nargs="?", default=plans.DEFAULT)
    run_options.arguments(parser)
    parser.add_argument("--trial-github-clock", action="store_true",
                        help="共享试跑按 GitHub 响应对应的北京时间取 Nightly，离线预览仍使用主机时间")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--plan", action="store_true", help="Inspect the suite offline, without Docker or credentials")
    args = parser.parse_args(argv)
    try:
        options = run_options.parse(args)
    except ValueError as exc:
        parser.error(str(exc))
    if options.all_cases and not (args.check or args.plan):
        parser.error("--all 仅用于 --check 或 --plan")
    if args.plan:
        try:
            return preview(args.config, options=options, env=os.environ)
        except ERRORS as exc:
            print("Invalid plan:", describe(exc), file=sys.stderr)
            return 2
    os.umask(0o077)
    # The read-only replay CLI must never inherit global TLS bypasses from a login shell.
    # Public downloads still require an independently pinned digest in public_downloads.
    if ((options.version or os.getenv("UCM_DAILY_REPLAY_WHEEL"))
            and os.getenv("UCM_AUTO_BUILD", "0") == os.getenv("UCM_RC_PUBLISH", "0") == "0"):
        for key in ("GIT_SSL_NO_VERIFY", "HARNESS_ALLOW_INSECURE_TLS"):
            if os.environ.pop(key, None):
                print(f"本次固定版本复验已清除全局 {key}，仅使用站点下载策略。", flush=True)
    env = dict(os.environ)
    if env.get("UCM_CA_BUNDLE"):
        os.environ["SSL_CERT_FILE"] = os.environ["GIT_SSL_CAINFO"] = env["UCM_CA_BUNDLE"]
    try:
        raw = args.config.read_bytes()
        request = plans.read(args.config, raw)
        spec = plans.merged_setting(request, "workspace")
        layout = workspace.resolved(env, spec)
        env.update(layout.environment())
        host_paths.check_outputs(env)
        with workspace.reserve(layout):
            opts = site_options(options, args.config, raw, env)
            clock = clock_sample(opts, env, args.check, args.trial_github_clock)
            kind = workspace.trigger(args.check, opts, service_context(env))
            folder = layout.create(kind, clock.epoch)
            print("BATCH_REPORT=" + str(folder / "summary.json"), flush=True)
            code = batch(args.config, folder, env, args.check, probe_connections=args.check,
                         options=options, trial_github_clock=args.trial_github_clock, clock=clock, raw=raw)
            if args.check:
                describe_check(folder, env)
                return code
            delivered = finish_delivery(folder, code, env)
            if verify_completed:
                import batch_view
                reviewed = batch_view.review(folder, document(folder / "summary.json"))
                print("TRIAL_REVIEW=" + json.dumps(reviewed, ensure_ascii=False))
                if reviewed["status"] != "verified":
                    return delivered or 2
            return delivered
    except BlockingIOError:
        print("Daily batch already running", file=sys.stderr)
    except ERRORS as exc:
        print(f"无法完成批次（{describe(exc)}）。请核对站点配置、工作目录和挂载权限", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
