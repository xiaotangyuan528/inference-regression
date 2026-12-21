"""Linux Docker batch controller. Each batch uses its configured workflow controller."""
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
from urllib.error import URLError
from urllib.parse import urlsplit

import delivery
import candidate_inputs
import artifact_mirror
import artifact_sources
import run_options
from candidates import read_token
import images
import matrix
import promotion
import releases
from evidence import decision_failure, document, service_context, verify_decisions
from case_evidence import verify_run, verify_engine_args
import preflight
import public_downloads
import host_paths
import notification_channels as channels
import execution_archive
from case_config import resolve as resolve_case
from criteria import phases, required_checks
import plans
import npu_policy
import runtime_limits
import progress

DRILL_REASON = "Daily preflight failure drill"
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
    if isinstance(exc, URLError):
        return delivery.problem(exc)
    if isinstance(exc, subprocess.CalledProcessError):
        return f"{Path(exc.cmd[0]).name} exited {exc.returncode}"
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"{Path(exc.cmd[0]).name} timed out"
    return str(exc)[:512]


def expand_case(cfg, name, *, diagnose=False):
    spec = cfg["cases"][name]
    if not isinstance(spec, dict):
        raise ValueError("Expected a case mapping")
    row = {**cfg["defaults"], **spec, "mode": plans.execution_mode(cfg)}
    if cfg.get("version") != 2:
        row["profile"] = npu_policy.bind(plans.definition(name), row)
        row.setdefault("variant", row["profile"].get("variant", "default"))
        row["profile"]["variant"] = row["variant"]
    alias = row["image_alias"] = row["image"]
    row["legacy"] = cfg.get("version") != 2
    try:
        row["image"], row["image_source"] = images.pinned_spec(cfg["images"][alias])
    except (KeyError, ValueError, TypeError):
        reason = f"images.{alias} 需要固定成品镜像完整 ID（sha256: 加 64 位十六进制）"
        if not diagnose:
            raise ValueError(reason) from None
        # Let a diagnostic run report missing model files and hardware in the same pass.
        row["image_error"] = reason
    row.update(runtime_limits.resolve(row))
    for key in ("min_free_hbm_mb", "min_disk_gib"):
        if type(row[key]) is not int or row[key] <= 0:
            field = "resources" if not row["legacy"] else "defaults"
            raise ValueError(f"{name} 请核对 {field}.{key}，需填写正整数")
    if (not Path(row["model"]).is_absolute() or not isinstance(row["devices"], str)
            or not re.fullmatch("[0-9]+(,[0-9]+)*", row["devices"])):
        raise ValueError(f"{name} 请核对模型绝对路径及物理卡编号（resources.devices）")
    if matrix.artifact(name, row) == "mooncake" and not Path(row["mooncake"]).is_absolute():
        raise ValueError("请在 mooncake 指定 Mooncake 配置文件的绝对路径")
    if not isinstance(row.get("variant", "default"), str):
        raise ValueError("Invalid model variant")
    return row


def blocked(phase, message):
    return dict(status="incomplete", phase=phase, error=message, exitCode=2)


def collect(session, name, rc, lock, profile=None, *, mode="dsh"):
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
    if rc == 0:
        profile = profile or plans.definition(name)
        kind = plans.ARTIFACT[profile["connector"]]
        output = session / run / "output"
        manifest = (output / (kind + "-result.json")).read_bytes()
        if (record["status"] != "passed" or record["phase"] != "passed"
                or hashlib.sha256(manifest).hexdigest() != lock
                or document(session / "case.json")["id"] != name):
            raise ValueError("Candidate or case does not match batch")
        verified = verify_run(session / run, name, profile, mode)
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
    verify_engine_args(session / (session / "run-id").read_text().strip(), expected)
    return framework


def execute(name, row, cmd, env, folder, entry, check, catalog=None):
    if row.get("profile"):
        frozen = folder / "plans" / name / "case.json"
        entry["planSha256"] = plans.digest(row["profile"])
        if plans.digest(plans.read(frozen)) != entry["planSha256"]:
            raise ValueError("Case plan changed between selection and execution")
        env["UCM_CASE_PLAN"] = str(frozen)
    if not check or "resources" not in entry:
        # A remote build/download or an earlier case can take long enough for host resources to change.
        entry["resources"] = preflight.inspect(row, name, env, folder, catalog)
    if check:
        entry["status"] = "ready"
        return 0
    entry["phase"] = "docker"
    index = folder / name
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
    evidence = collect(session, name, actual, row["manifest_lock"], row.get("profile"), mode=mode)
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
        if (entry["phase"] == "configuration" or entry["phase"].startswith("release-")) and (
                "error" in entry and not report.get("error")):
            print(f"  - {name} {entry['error']}", file=sys.stderr)


def batch(config, folder, env, check=False, *, probe_connections=False, shared=False,
          replay_wheel=None, options=None):
    options = options or run_options.Selection(shared=shared, version=replay_wheel or "", wheel_only=bool(replay_wheel))
    env = dict(env)
    result = {"batch": folder.name, "mode": "check" if check else "unknown",
              "status": "incomplete", "phase": "configuration", "started": time.time(), "cases": {}}
    if not check:
        result["host"] = service_context(env)
    target = folder / "summary.json"
    code = 2
    enabled = ()
    staging = None
    try:
        raw = config.read_bytes()
        if options.all_cases and not check:
            raise ValueError("--all 仅用于预览和预检，不允许直接执行全部用例")
        result.update(trial=options.trial, selection=options.describe())
        cfg = options.configure(config, raw)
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
        policy = plans.rules()
        result["configurationSha256"] = plans.configuration_digest(cfg, raw, policy)
        enabled = matrix.enabled_cases(cfg)
        result["enabledCases"] = list(enabled)
        result["scheduledCases"] = cfg.get("scheduled_cases", list(enabled))
        result["inactiveCases"] = sorted(set(matrix.catalog(cfg)) - set(enabled))
        result["missingReleaseCases"] = sorted(set(policy["wheel_required"]) - set(enabled))
        result["artifacts"] = {}
        result["configured"] = sorted(set(enabled) & cfg["cases"].keys())
        rows = {}
        for name in enabled:
            if name not in cfg["cases"]:
                reason = cfg.get("errors", {}).get(name, "Missing mandatory daily case")
                result["cases"][name] = blocked("configuration", f"{config} · {name} · {reason}")
                continue
            try:
                row = expand_case(cfg, name, diagnose=check)
                row["site"] = str(config)
                artifact_sources.spec(matrix.artifact(name, row))
                plans.stage(folder / "plans" / name, cfg, name, row["profile"])
                result["artifacts"][name] = matrix.artifact(name, row)
                rows[name] = row
            except ERRORS as exc:
                result["cases"][name] = blocked("configuration", f"{config} · {name} · {describe(exc)}")
        mirror = "" if options.local else artifact_mirror.configured(env)
        result["artifactProvider"] = "local" if options.local else "mirror" if mirror else "github"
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
        if not check and env.get("UCM_DAILY_DRILL") == "1":
            result["drill"] = "preflight"
            raise ValueError(DRILL_REASON)
        problems = environment_issues(env, check_credentials=check, mode=mode, check_notification=check)
        if problems:
            result["issues"] = problems
            if not check:
                if mode == "dsh":
                    validate_dsh(env)
                raise ValueError(f"请检查 {host_paths.ENV_FILE}，共有 {len(problems)} 项配置异常")
        for key in ("UCM_DAILY_WHEEL_BASE", "UCM_DAILY_MOONCAKE_BASE", "UCM_RELEASE_LOCK",
                    "UCM_STAGED_CANDIDATE"):
            env.pop(key, None)
        env["UCM_DAILY_MC_SHA"] = cfg.get("mooncake_sha", "")
        if not check and env.get("UCM_KEEP_DAYS"):
            from retention import expire
            result["phase"] = "retention"
            expire(folder.parent, int(env["UCM_KEEP_DAYS"]))
        result["phase"] = "preflight"
        save(target, result)
        catalog = images.Catalog()
        available = {}
        for name, row in rows.items():
            try:
                available[name] = preflight.inspect(row, name, env, folder, catalog)
            except ERRORS as exc:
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
        kinds = {result["artifacts"][name] for name in available}
        if kinds:
            result.update(candidate_inputs.select(options, kinds, env, folder, cfg, check, pins))
            public_downloads.filter_selection(result, pins)
            env["UCM_DAILY_SDK_SHA"] = result["source"]
            if not check:
                if not options.trial:
                    track_selection(folder, result)
                result["phase"] = "candidate-download"
                save(target, result)
                staging = tempfile.TemporaryDirectory(dir=folder, prefix="inputs.")
                for kind in sorted(kinds & result["candidates"].keys()):
                    item = result["candidates"][kind]
                    repo = result["repositories"][kind]
                    transfer_start = time.monotonic()
                    try:
                        releases.stage(kind, item, Path(staging.name) / kind,
                                       result["source"], env["UCM_DAILY_MC_SHA"],
                                       **({"manifest_sha": pins[kind]} if pins else {}),
                                       **({"staged": Path(options.local)} if options.local else {}),
                                       **({"mirror": mirror} if mirror else {}))
                        repo["download"] = "verified"
                    except ERRORS as exc:
                        repo.update(status="incomplete", phase="download", error=delivery.problem(exc))
                        del result["candidates"][kind]
                    finally:
                        repo["downloadSeconds"] = round(time.monotonic() - transfer_start, 3)
        ready = {}
        for name, resources in available.items():
            row = rows[name]
            kind = result["artifacts"][name]
            item = result["candidates"].get(kind)
            if not item:
                issue = result["repositories"][kind]
                entry = blocked("release-" + issue["phase"], issue["error"])
                entry["resources"] = resources
                result["cases"][name] = entry
                continue
            row["manifest_lock"] = item["lock"]
            row["candidate"] = item
            env["UCM_DAILY_" + kind.upper() + "_BASE"] = item["base"]
            ready[name] = row
        result["phase"] = "cases"
        save(target, result)

        def run(name, cmd, child):
            entry = result["cases"][name] = dict(status="incomplete", phase="preflight", resources=available[name])
            started = time.monotonic()
            save(target, result)
            try:
                if not check:
                    child["UCM_STAGED_CANDIDATE"] = str(Path(staging.name) / result["artifacts"][name])
                rc = execute(name, rows[name], cmd, child, folder, entry, check, catalog)
            except ERRORS as exc:
                entry["status"] = "incomplete"
                entry["error"] = describe(exc)
                if isinstance(exc, host_paths.Problems):
                    entry["issues"] = exc.issues
                rc = 2
            run_dir = None if check else progress.identify(folder / name, mode)
            if run_dir:
                entry.update(session=str(run_dir.parent), runId=run_dir.name)
                state = progress.object_at(run_dir / "result.json") or progress.object_at(run_dir / "state.json")
                entry.update(progress.details(run_dir, entry["phase"], state.get("steps", {})))
                if entry.get("failure"):
                    entry["error"] = entry["failure"]["message"]
                    print(f"[{name}] {entry['phase']} {entry['error']}，日志 {run_dir / entry['failure']['log']}",
                          file=sys.stderr, flush=True)
                if entry["stepDurationsSeconds"]:
                    elapsed = " ".join(f"{k}={v:g}s" for k, v in entry["stepDurationsSeconds"].items())
                    print(f"[{name}] 各步骤耗时 {elapsed}", flush=True)
                entry["release"] = preflight.release_state(entry["runId"], rows[name], entry.get("resources"))
                if entry["release"]["status"] != "observed":
                    print(f"[{name}] 资源释放未确认 {entry['release']['status']}，未终止其他进程", file=sys.stderr)
                    if rc == 0:
                        entry.update(workflowStatus=entry["status"], status="incomplete", phase="resource-release",
                                     error="资源释放未确认，未终止其他进程")
                        rc = 2
            entry["durationSeconds"] = round(time.monotonic() - started, 3)
            entry["exitCode"] = rc
            save(target, result)
            return rc

        # Downloads are staged by the host. Do not forward its exceptions, proxies or credentials.
        host_only = {"UCM_BUILD_TOKEN_FILE", "UCM_RC_TOKEN_FILE", *channels.HOST_ONLY,
                     "UCM_CANDIDATE_MIRROR", public_downloads.SWITCH, *public_downloads.PINS.values()}
        child_env = {k: v for k, v in env.items() if k not in host_only
                     and k.lower() not in ("https_proxy", "http_proxy", "all_proxy")}
        code = matrix.submit(ready, child_env, runner=run, mode=mode) if ready else 2
        if code != 3 and (set(result["cases"]) != set(enabled) or set(ready) != set(enabled)):
            code = 2
        result["status"] = {0: "ready" if check else "passed", 1: "failed",
                            2: "incomplete", 3: "workflow_error"}[code]
        result["caseStatus"] = result["status"]
        if not check:
            result["phase"] = "archive"
            if not execution_archive.record(folder, result, save):
                raise ValueError("无法写入或复核执行归档 execution.json")
            result["phase"] = "rc-gate"
            save(target, result)
            result["rc"] = promotion.decide(folder, result, env, policy)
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
        print(f"批次未完成，阶段 {result['phase']}，{result['error']}", file=sys.stderr)
    finally:
        if staging is not None:
            try:
                staging.cleanup()
            except OSError:
                result["cleanupWarning"] = "Could not remove temporary input directory"
        result.update(exitCode=code, finished=time.time())
        if not check and "archiveStatus" not in result:
            execution_archive.record(folder, result, save)
        save(target, result)
        print_issues(result)
    return code


def notify(folder, code, env):
    when = env.get("UCM_NOTIFY_WHEN", "failure")
    if when not in ("failure", "always") or (when == "failure" and code == 0):
        return "disabled" if when == "off" else "not-required"
    (folder / "run-id").write_text(folder.name)
    (folder / "exit-code").write_text(str(code))
    env = channels.environment(env)
    with (folder / "notification.log").open("w") as log:
        sent = subprocess.run([sys.executable, str(Path(__file__).with_name("notify.py")), str(folder)],
                              env=env, stdout=log, stderr=subprocess.STDOUT, timeout=35)
    receipt = folder / "notification.json"
    if sent.returncode == 0 and receipt.is_file():
        saved = document(receipt)
        if (saved.get("channel", "xiaoluban") == channels.name(env)
                and saved.get("state") == channels.channel(env).delivered):
            return saved["state"]
    return "unknown"


def finish_delivery(folder, code, env):
    """Preserve the case verdict. A missing required receipt fails the service separately."""
    path = folder / "summary.json"
    report = document(path)
    report["notificationChannel"] = channels.name(env)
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
        if entry.get("resources"):
            data = entry["resources"]
            print(f"IMAGE={data['image']} MODEL={data['model']} TP={data['tpSize']} "
                  f"VARIANT={data.get('modelVariant', 'default')}")
            if data.get("modelPath"):
                print(f"模型路径 {data['modelPath']}，权重 {data['weightBytes'] / 2**30:.2f} GiB")
    if report.get("trial") and report.get("scheduledCases"):
        print("本次仅检查所选用例。每日清单保持为 " + ", ".join(report["scheduledCases"]))
    print(f"CHECK_RESULT={report['status']} 预检不计入正式验收。")


def preview(config, *, shared=False, options=None):
    raw = config.read_bytes()
    options = options or run_options.Selection(shared=shared)
    cfg = options.configure(config, raw)
    selected = matrix.enabled_cases(cfg)
    overview = dict(trial=options.trial, selection=options.describe(), mode=plans.execution_mode(cfg),
                    scheduledCases=cfg.get("scheduled_cases", list(selected)), enabledCases=list(selected), cases={},
                    configurationSha256=plans.configuration_digest(cfg, raw),
                    missingReleaseCases=sorted(set(plans.rules()["wheel_required"]) - set(selected)))
    errors = {}
    for name in matrix.catalog(cfg):
        try:
            if name in cfg.get("errors", {}):
                raise ValueError(cfg["errors"][name])
            row = cfg["cases"][name]
            profile = row.get("profile") or plans.definition(name)
            try:
                images.pinned_spec(cfg["images"][row["image"]])
                pinned = True
            except (KeyError, TypeError, ValueError):
                pinned = False
            artifact_sources.spec(matrix.artifact(name, row))
            overview["cases"][name] = dict(
                enabled=name in selected, scheduled=name in overview["scheduledCases"],
                image=row["image"], imagePinConfigured=pinned, model=row["model"],
                devices=row.get("devices", cfg["defaults"]["devices"]),
                exclusive=cfg["defaults"].get("exclusive", True),
                minFreeHBMmb=row.get("min_free_hbm_mb", cfg["defaults"]["min_free_hbm_mb"]),
                launchEnv=row.get("launch_env", {}), launchEnvSource=row.get("launch_env_source", {}),
                modelSource=row.get("model_source", "legacy"),
                limits=runtime_limits.describe({**cfg["defaults"], **row}),
                engineMemoryArgs=npu_policy.arguments(profile),
                cardModel=cfg["defaults"].get("card_model"),
                variant=row.get("variant", "default"), scenario=profile["scenario"],
                dataset=profile["dataset"], backend=profile["backend"],
                connector=profile["connector"], engine=profile["engine"], layerwise=profile["layerwise"],
                artifact=matrix.artifact(name, row), steps=[s["id"] for s in profile["workflow"]],
                checks={p: sorted(required_checks(name, p, profile)) for p in phases(profile)},
                minimumDeltas=profile.get("minimum_deltas", {}), planSha256=plans.digest(profile))
        except ERRORS as exc:
            errors[name] = describe(exc)
    overview["errors"] = {k: v for k, v in errors.items() if k in selected}
    overview["inactiveErrors"] = {k: v for k, v in errors.items() if k not in selected}
    print(json.dumps(overview, indent=2, ensure_ascii=False))
    return 2 if overview["errors"] else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path, nargs="?", default=plans.DEFAULT)
    run_options.arguments(parser)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--plan", action="store_true", help="Inspect the suite offline, without Docker or credentials")
    args = parser.parse_args()
    try:
        options = run_options.parse(args)
    except ValueError as exc:
        parser.error(str(exc))
    if options.all_cases and not (args.check or args.plan):
        parser.error("--all 仅用于 --check 或 --plan")
    if args.plan:
        try:
            return preview(args.config, options=options)
        except ERRORS as exc:
            print("Invalid plan:", describe(exc), file=sys.stderr)
            return 2
    import fcntl
    os.umask(0o077)
    env = dict(os.environ)
    if env.get("UCM_CA_BUNDLE"):
        os.environ["SSL_CERT_FILE"] = os.environ["GIT_SSL_CAINFO"] = env["UCM_CA_BUNDLE"]
    try:
        archive = host_paths.check_outputs(env).resolve()
        env["UCM_DAILY_ARCHIVE"] = str(archive)
        archive.mkdir(parents=True, exist_ok=True)
        lock_file = (archive / "nightly.lock").open("a")
    except (OSError, host_paths.Problems) as exc:
        print(f"无法准备工作盘或报告目录（{exc}）。请核对 {host_paths.ENV_FILE} 的 "
              "UCM_DOCKER_WORK_ROOT 和 UCM_DAILY_ARCHIVE", file=sys.stderr)
        return 2
    with lock_file as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Daily batch already running", file=sys.stderr)
            return 2
        folder = Path(tempfile.mkdtemp(prefix="batch.", dir=archive))
        print("BATCH_REPORT=" + str(folder / "summary.json"), flush=True)
        code = batch(args.config, folder, env, args.check, probe_connections=args.check,
                     options=options)
        if args.check:
            describe_check(folder, env)
            return code
        return finish_delivery(folder, code, env)


if __name__ == "__main__":
    sys.exit(main())
