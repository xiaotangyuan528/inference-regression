"""Local, read-only views of one immutable batch identity, independent of the systemd unit."""
from collections import deque
import json
from pathlib import Path
import re
import time

import plans
import progress
import execution_archive
from case_evidence import verify_case
from ascend_devices import verified_session_resources

BATCH = re.compile(r"batch\.[a-zA-Z0-9_-]+")


def summary(folder):
    file = folder / "summary.json"
    if folder.is_symlink() or file.is_symlink() or not file.is_file():
        raise ValueError("无有效批次报告")
    report = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(report, dict) or report.get("batch") != folder.name:
        raise ValueError("批次目录与报告不一致")
    return report


def find(root, batch=None):
    if batch:
        if not BATCH.fullmatch(batch):
            raise ValueError("请指定 batch. 开头的批次名")
        folder = root / batch
        return folder, summary(folder)
    newest = None
    for folder in root.glob("batch.*"):
        if not BATCH.fullmatch(folder.name):
            continue
        try:
            data = summary(folder)
            if data.get("mode") == "check":
                continue
            stamp = float(data["started"])
            if not newest or stamp > newest[0]:
                newest = stamp, folder, data
        except (KeyError, TypeError, OSError, ValueError):
            continue
    if not newest:
        raise ValueError(f"{root} 下还没有实际运行的批次。预检请用 --batch 指定")
    return newest[1:]


def status(folder, report):
    print(f'BATCH_REPORT={folder / "summary.json"}')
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
        if ("finished" not in report and "exitCode" not in entry and (folder / name).is_file()
                and not (folder / name).is_symlink()):
            run = progress.identify(folder / name, report["mode"])
            if run and not (run / "result.json").exists():
                phase = progress.snapshot(folder / name, report["mode"], int(time.time()-report["started"]))[1]
        print(name, item.get("version", "-"), phase, entry.get("status", "-"),
              entry.get("runId", ""), entry.get("error", ""))


def log_paths(folder, report, case=None):
    for name in report.get("enabledCases", ()):
        if (case and case != name) or not plans.CASE_ID.fullmatch(name) or (folder / name).is_symlink():
            continue
        run = progress.identify(folder / name, report["mode"])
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
    cases = report.get("cases")
    if not isinstance(cases, dict):
        status, cases = "incomplete", {}
    if report.get("caseStatus") == "passed":
        enabled = report.get("enabledCases")
        if (not isinstance(enabled, list) or not enabled or not all(isinstance(n, str) for n in enabled)
                or len(enabled) != len(cases) or set(enabled) != set(cases)):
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
            checked.append(name)
            if row.get("status") != "passed":
                continue
            kind = report["artifacts"][name]
            candidate = report["candidates"][kind]
            if candidate["source_sha"] != report["source"]:
                raise ValueError("Candidate revision mismatch")
            identifier = verify_case(folder, name, row, candidate, kind=kind, mode=report["mode"])
            executions[name] = dict(runId=identifier, version=candidate["version"], source=candidate["source_sha"])
            proof.append(name)
            budget = report.get("sharedHbm", {}).get(name)
            if not verified_session_resources(row, plan, report["exclusive"], budget):
                raise ValueError("Incomplete resource evidence")
            released.append(name)
        except (OSError, ValueError, TypeError, RuntimeError, KeyError, IndexError, AttributeError):
            status = "incomplete"
    return dict(status=status, plans=checked, caseStatus=report.get("caseStatus", "unknown"),
                mode=report.get("mode"), runs=executions, serviceExitCode=report.get("serviceExitCode"),
                notification=(report.get("notification") or {}).get("state", "unavailable"),
                functionalEvidence=proof, resourcesReleased=released,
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
            print(json.dumps({"batch": folder.name, **verification}, ensure_ascii=False, indent=2))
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
