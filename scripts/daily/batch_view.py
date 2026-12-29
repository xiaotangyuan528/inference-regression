"""Local, read-only views of one immutable batch identity, independent of the systemd unit."""
import workspace
from collections import deque
import json
from pathlib import Path
import time

import plans
import progress
import execution_archive
import input_evidence
from case_evidence import verify_case
from scenarios import combined
from ascend_devices import verified_session_resources

BATCH = workspace.BATCH


def summary(folder):
    file = folder / "summary.json"
    if not workspace.safe(folder) or file.is_symlink() or not file.is_file():
        raise ValueError("无有效批次报告")
    report = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(report, dict) or report.get("batch") != workspace.batch_id(folder):
        raise ValueError("批次目录与报告不一致")
    return report


def find(root, batch=None):
    if batch:
        folder = workspace.find(root, batch)
        return folder, summary(folder)
    newest = None
    for folder in workspace.folders(root):
        try:
            stamp = workspace.dated(folder)
            if stamp and stamp[1] in ("trial", "check", "build"):
                continue
            data = summary(folder)
            if (data.get("mode") == "check" or data.get("trial") or data.get("replayWheel")
                    or data.get("triggerKind") in {"trial", "check", "build"}):
                continue
            stamp = float(data["started"])
            if not newest or stamp > newest[0]:
                newest = stamp, folder, data
        except (KeyError, TypeError, OSError, ValueError):
            continue
    if not newest:
        raise ValueError(f"{root} 下还没有实际运行的批次。预检请用 --batch 指定")
    workspace.find(root, workspace.batch_id(newest[1]))
    return newest[1:]


def status(folder, report):
    print(f'BATCH_REPORT={folder / "summary.json"}')
    if report.get("performance"):
        print(f'AISBench 性能试跑 {report["performance"]}，仅记录测量，不计功能验收和 RC')
    print(f'{report.get("mode")}  {report.get("phase")}  '
          f'{report.get("status") if "finished" in report else "未结束"}  '
          f'通知={report.get("notification", {}).get("state", "-")}')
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
            if partial and not (joint and row.get("testStatus")):
                continue
            kind = report["artifacts"][name]
            candidate = input_evidence.verify(report, name, kind)
            identifier = verify_case(folder, name, row, candidate, kind=kind, mode=report["mode"], partial=partial)
            if any(other["runId"] == identifier for other in executions.values()):
                raise ValueError("Duplicate run ID")
            executions[name] = dict(runId=identifier, version=candidate["version"], source=candidate["source_sha"],
                                    artifact=kind, sha256=candidate["sha256"])
            if joint:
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
                import tc02_acceptance
                history = tc02_acceptance.history(Path(root), include_trials=True)
                verification["service"] = service_review.inspect(folder, report, verification, history)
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
