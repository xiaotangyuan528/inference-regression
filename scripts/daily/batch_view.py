"""Local, read-only views of one immutable batch identity, independent of the systemd unit."""
import workspace
from collections import deque
from datetime import datetime
import json
import math
from pathlib import Path
import time

import plans
import progress
import execution_archive
import input_evidence
from scheduler_evidence import delivery_succeeded
from case_evidence import verify_case
from scenarios import combined
from ascend_devices import verified_session_resources

BATCH = workspace.BATCH


def summary(folder, *, skip_checks=False):
    file = folder / "summary.json"
    if not workspace.safe(folder) or file.is_symlink() or not file.is_file():
        raise ValueError("无有效批次报告")
    report = json.loads(file.read_text(encoding="utf-8"))
    # Legacy preflights could be written before a batch id was assigned.
    if skip_checks and isinstance(report, dict) and report.get("mode") == "check" and not workspace.dated(folder):
        return None
    if not isinstance(report, dict) or report.get("batch") != workspace.batch_id(folder):
        raise ValueError("批次目录与报告不一致")
    return report


def history(root, *, include_trials=False):
    """Retain broken runs in the same order as healthy ones, for status and acceptance."""
    rows = []
    for folder in workspace.folders(root):
        stamp = workspace.dated(folder)
        if stamp and (stamp[1] in ("check", "build") or (not include_trials and stamp[1] == "trial")):
            continue
        try:
            data = summary(folder, skip_checks=True)
            if data is None:
                continue
            kind = data.get("triggerKind")
            if stamp and kind is not None and kind != stamp[1]:
                raise ValueError("批次类型与目录不一致")
            trial = kind == "trial" or data.get("trial") or data.get("replayWheel") is not None
            if not stamp and (kind in ("check", "build") or (not include_trials and trial)):
                continue
            started = data["started"]
            if type(started) not in (int, float) or not math.isfinite(started):
                raise ValueError("批次开始时间无效")
        except (KeyError, TypeError, OSError, ValueError, OverflowError, RecursionError):
            started, data = folder.stat().st_mtime, {}
        rows.append((started, folder, data))

    def order(row):
        started, folder, data = row
        stamp = workspace.dated(folder)
        # A compensated host can be hours ahead. Use the business slot even for missing summaries.
        slot = started
        if stamp:
            local = datetime.strptime(folder.parent.name + stamp[2], "%Y-%m-%d%H%M%S")
            slot = local.replace(tzinfo=workspace.BEIJING).timestamp()
        return slot, not data, started, folder

    return sorted(rows, key=order, reverse=True)


def find(root, batch=None):
    if batch:
        folder = workspace.find(root, batch)
        return folder, summary(folder)
    rows = history(root)
    if not rows:
        raise ValueError(f"{root} 下还没有实际运行的批次。预检请用 --batch 指定")
    _, folder, data = rows[0]
    workspace.find(root, workspace.batch_id(folder))
    if not data:
        raise ValueError(f"最新批次 {workspace.batch_id(folder)} 摘要缺失或损坏，请检查 {folder / 'summary.json'}")
    return folder, data


def status(folder, report):
    print(f'BATCH_REPORT={folder / "summary.json"}')
    if report.get("performance"):
        print(f'AISBench 性能试跑 {report["performance"]}，仅记录测量，不计功能验收和 RC')
    verdict = report.get("status") if "finished" in report else "未结束"
    if verdict == "passed" and report.get("mode") != "check" and not delivery_succeeded(report):
        verdict = "服务未确认"
    print(f'{report.get("mode")}  {report.get("phase")}  {verdict}  '
          f'通知={report.get("notification", {}).get("state", "-")}  '
          f'业务日={report.get("businessDate", "-")}  触发={report.get("triggerKind", "-")}')
    print(f'用例={report.get("caseStatus", "-")}  归档={report.get("archiveStatus", "-")}  '
          f'制品源={report.get("artifactProvider", "-")}  '
          f'RC={report.get("rc", {}).get("status", "-")}  '
          f'服务退出码={report.get("serviceExitCode", "-")}')
    if report.get("error"):
        print(report["error"])
    for name in report.get("enabledCases", ()):
        if not plans.CASE_ID.fullmatch(name):
            continue
        entry = report.get("cases", {}).get(name, {})
        item = report.get("candidates", {}).get(report.get("artifacts", {}).get(name), {})
        phase = entry.get("phase", "pending")
        if ("finished" not in report and "exitCode" not in entry and (workspace.index(folder, name)).is_file()
                and not (workspace.index(folder, name)).is_symlink()):
            run = progress.identify(workspace.index(folder, name), report["mode"])
            if run and not (run / "result.json").exists():
                phase = progress.snapshot(workspace.index(folder, name), report["mode"], int(time.time()-report["started"]))[1]
        print(name, item.get("version", "-"), phase, entry.get("status", "-"),
              entry.get("runId", ""), entry.get("error", ""))
        if not entry.get("testStatus"):
            continue
        print(" ", "  ".join(f"{k}={v}" for k, v in entry["testStatus"].items()))
        for tier, measurement in entry.get("performance", {}).items():
            latency = measurement["latencyMs"]
            cache = measurement["cache"]
            print(f'  {tier}  TTFT={latency["TTFT"]["Average"]} ms  TPOT={latency["TPOT"]["Average"]} ms'
                  f'  输出吞吐={measurement["throughput"]["Output Token Throughput"]} token/s'
                  f'  HBM={cache["hbmHitRate"]:.2%}  FAKE={cache["ucmHitRate"]:.2%}')


def log_paths(folder, report, case=None):
    for name in report.get("enabledCases", ()):
        if (case and case != name) or not plans.CASE_ID.fullmatch(name) or (workspace.index(folder, name)).is_symlink():
            continue
        run = progress.identify(workspace.index(folder, name), report["mode"])
        if not run:
            continue
        for path in [run.parent / "docker.log", *(run / (s + ".log") for s in progress.LABELS),
                     *(run / "output" / (s + ".log") for s in progress.ENGINES.values())]:
            if path.is_file() and not path.is_symlink() and not path.parent.is_symlink():
                yield name, path


def tail(path, positions, lines):
    # Read at most 256 KiB on the initial tail, even for multi-GB engine logs.
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        old = positions.get(path)
        initial = old is None or old > size
        stream.seek(max(0, size-262144) if initial else old)
        text = stream.read().decode("utf-8", errors="replace")
        positions[path] = stream.tell()
    if initial:
        return "".join(deque(text.splitlines(keepends=True), maxlen=lines))
    return text


def review(folder, report):
    """Only use archived inputs. A successful consistency check never authorizes publication."""
    status = execution_archive.verify(folder, report)
    checked, proof, released, executions = [], [], [], {}
    measurements, components = {}, {}
    cases = report.get("cases")
    if not isinstance(cases, dict):
        status, cases = "incomplete", {}
    if report.get("caseStatus") == "passed":
        enabled = report.get("enabledCases")
        if (not isinstance(enabled, list) or not enabled or not all(isinstance(n, str) for n in enabled)
                or len(enabled) != len(cases) or set(enabled) != set(cases)
                or (report.get("executionPolicy") == "assigned" and report.get("executionOrder") != enabled)):
            status = "incomplete"
    for name, row in cases.items():
        if not isinstance(row, dict) or not plans.CASE_ID.fullmatch(name):
            status = "incomplete"
            continue
        if report.get("caseStatus") == "passed" and row.get("status") != "passed":
            status = "incomplete"
        if not row.get("planSha256"):
            if row.get("status") == "passed":
                status = "incomplete"
            continue
        try:
            plan = plans.verify_snapshot(folder, name, row["planSha256"])
            joint = combined(plan.get("performance", {}))
            if joint:
                if (report.get("mode") != "script" or report.get("environment") != "a2"
                        or "performance" in report or (row.get("status") == "passed" and not row.get("testStatus"))):
                    raise ValueError("Invalid combined plan")
            elif ("performance" in plan or "performance" in report) and (
                    report.get("trial") is not True or report.get("mode") != "script"
                    or report.get("triggerKind") != "trial" or report.get("environment") != "a2"
                    or report.get("enabledCases") != [name] or not report.get("performance")
                    or plan.get("performance", {}).get("cache") != report["performance"]):
                raise ValueError("Invalid performance trial")
            checked.append(name)
            partial = row.get("status") != "passed"
            unavailable = plan.get("test_issues")
            if unavailable and (not partial or row.get("testIssues") != unavailable):
                raise ValueError("Unreported test planning error")
            if partial and not ((joint or unavailable) and row.get("testStatus")):
                continue
            kind = report["artifacts"][name]
            candidate = input_evidence.verify(report, name, kind)
            identifier = verify_case(folder, name, row, candidate, kind=kind, mode=report["mode"], partial=partial)
            if any(other["runId"] == identifier for other in executions.values()):
                raise ValueError("Duplicate run ID")
            executions[name] = dict(runId=identifier, version=candidate["version"], source=candidate["source_sha"],
                                    artifact=kind, sha256=candidate["sha256"])
            if joint or unavailable:
                components[name] = row["testStatus"]
            if "performance" in plan and "performance" in row:
                measurements[name] = row["performance"]
            if "performance" not in plan or (joint and row["testStatus"].get("functional") == "passed"):
                proof.append(name)
            budget = report.get("sharedHbm", {}).get(name)
            if not verified_session_resources(row, plan, report["exclusive"], budget):
                raise ValueError("Incomplete resource evidence")
            released.append(name)
        except (OSError, ValueError, TypeError, RuntimeError, KeyError, IndexError, AttributeError):
            status = "incomplete"
    receipt = report.get("notification", {})
    if not isinstance(receipt, dict):
        status, receipt = "incomplete", {}
    if "performance" in report and (receipt.get("state") != "disabled"
                                   or report.get("rc", {}).get("status") != "not-applicable"):
        status = "incomplete"
    return dict(status=status, plans=checked, caseStatus=report.get("caseStatus", "unknown"),
                businessDate=report.get("businessDate"), triggerKind=report.get("triggerKind"),
                executionOrder=report.get("executionOrder"), executionPolicy=report.get("executionPolicy"),
                mode=report.get("mode"), runs=executions, serviceExitCode=report.get("serviceExitCode"),
                notification=receipt.get("state", "unavailable"),
                functionalEvidence=proof, resourcesReleased=released,
                **({"performanceEvidence": measurements} if measurements or "performance" in report else {}),
                **({"testStatus": components} if components else {}),
                resourcePolicy="exclusive" if report.get("exclusive") is True else "shared",
                trial=report.get("trial", True), rc=report.get("rc", {}).get("status", "unavailable"))


def show(args, root):
    folder, report = find(Path(root), args.batch)
    if args.action == "report":
        if getattr(args, "verify", False):
            verification = review(folder, report)
            ok = verification["status"] == "verified"
            if getattr(args, "service", False):
                import service_review
                rows = history(Path(root), include_trials=True)
                verification["service"] = service_review.inspect(folder, report, verification, rows)
                ok = ok and verification["service"]["result"] == "passed"
            print(json.dumps({"batch": workspace.batch_id(folder), **verification}, ensure_ascii=False, indent=2))
            return 0 if ok else 2
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    status(folder, report)
    if args.action == "status":
        return 0
    if not 1 <= args.lines <= 10000 or (args.case and args.case not in report.get("enabledCases", ())):
        raise ValueError("核对 --case 或 --lines（1 至 10000）")
    positions = {}
    while True:
        for name, path in log_paths(folder, report, args.case):
            text = tail(path, positions, args.lines)
            if text:
                print(f"\n[{name}] {path}\n{text}", end="", flush=True)
        if not args.follow or "finished" in report:
            if not positions:
                print("还没有生成用例日志，请先查看批次阶段和错误信息。")
            return 0
        time.sleep(2)
        report = summary(folder)
