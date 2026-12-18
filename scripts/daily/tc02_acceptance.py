"""A2 acceptance without changes to the original evidence. Recheck real batch evidence, systemd attribution and delivery separately."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import nightly
from case_evidence import verify_case
from host_paths import SITE, output_paths
import releases
from evidence import document
import plans

SERVICE = "kvclient-daily.service"
TIMER = "kvclient-daily.timer"
DRILL = "kvclient-daily-drill.service"


def journal_matches(folder, report, unit=SERVICE):
    invocation = report["host"].get("invocationId", "")
    if not re.fullmatch("[0-9a-f]{32}", invocation):
        return False
    try:
        log = subprocess.check_output(
            ["journalctl", "--no-pager", "-q", "-o", "cat", "_SYSTEMD_UNIT=" + unit,
             "_SYSTEMD_INVOCATION_ID=" + invocation],
            text=True, errors="replace", stderr=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return ("BATCH_REPORT=" + str(folder / "summary.json")) in log.splitlines()


def timer_matches(folder, report):
    host = report["host"]
    trigger = host.get("triggerTimeUs")
    # TriggeredBy= lists possible triggers. Neither it nor a start near 01:00 proves a timer fired.
    return (host.get("triggerUnit") == TIMER and type(trigger) is int
            and 0 < trigger <= report["started"] * 1_000_000
            and journal_matches(folder, report))


def receipt(folder, report):
    try:
        return (report["notification"] == {"state": "confirmed", "policy": "always"}
                and document(folder / "notification.json")["state"] == "confirmed"
                and (folder / "run-id").read_text().strip() == folder.name
                and (folder / "exit-code").read_text().strip() == str(report["exitCode"])
                and report["deliveryFinished"] >= report["finished"])
    except (OSError, ValueError, TypeError, KeyError):
        return False


def history(root):
    """Keep the most recent real run, even if incomplete. Never cherry-pick an older success."""
    rows = []
    for folder in root.glob("batch.*"):
        if not folder.is_dir() or folder.is_symlink():
            continue
        try:
            report = document(folder / "summary.json")
            if report.get("mode") == "check" or report.get("trial") or report.get("replayWheel") is not None:
                continue
            if report["batch"] != folder.name or not isinstance(report["started"], (int, float)):
                raise ValueError("Unidentified batch")
            rows.append((report["started"], folder, report))
        except (OSError, KeyError, ValueError):
            rows.append((folder.stat().st_mtime, folder, {}))
    return sorted(rows, reverse=True)


def matching_scope(report, digest, mode, selected):
    host = report.get("host") or {}
    return (not report.get("trial") and report.get("replayWheel") is None
            and report.get("mode") == mode and report.get("enabledCases") == list(selected)
            and set(report.get("cases", {})) == set(selected)
            and report.get("configurationSha256") == digest
            and host.get("os") == "Linux" and host.get("architecture") in {"arm64", "aarch64"})


def recovery(previous, current, received):
    if not previous:
        return "missing-failure"
    _, folder, report = previous
    if (not matching_scope(report, current["configurationSha256"], current["mode"], current["enabledCases"])
            or report.get("status") not in ("failed", "incomplete", "workflow_error")
            or report.get("serviceExitCode") not in (1, 2, 3)
            or report.get("serviceExitCode") != report.get("exitCode")
            or not any(entry.get("phase") and entry.get("status") in ("failed", "incomplete", "workflow_error")
                       for entry in report["cases"].values())
            or not 0 < report["started"] <= report.get("finished", 0)
            or not report["finished"] <= report.get("deliveryFinished", 0) <= current["started"]
            or report["host"].get("invocationId") == current["host"].get("invocationId")):
        return "missing-failure"
    if not (journal_matches(folder, report) or journal_matches(folder, report, DRILL)):
        return "failure-journal-missing"
    if not receipt(folder, report):
        return "failure-receipt-unconfirmed"
    return "confirmed" if folder.name in received else "failure-WeLink-unconfirmed"


def check_drill(root, config, started):
    rows = history(root)
    if rows and rows[0][0] >= started:
        _, folder, report = rows[0]
        raw = config.read_bytes()
        cfg = plans.load(config, raw)
        mode = plans.execution_mode(cfg)
        if (matching_scope(report, plans.configuration_digest(cfg, raw), mode, nightly.matrix.enabled_cases(cfg))
                and report.get("phase") == "configuration" and report.get("status") == "incomplete"
                and report.get("drill") == "preflight" and report.get("error") == nightly.DRILL_REASON
                and report.get("exitCode") == report.get("serviceExitCode") == 2
                and journal_matches(folder, report, DRILL) and receipt(folder, report)):
            return dict(drill="expected-failure-confirmed", mode=mode, batch=folder.name,
                        notificationReceipt=True, acceptance="pending")
    return dict(drill="incomplete", acceptance="pending")


def resources_released(entry, row):
    before = entry["resources"]
    after = entry.get("release") or {}
    devices = row["devices"].split(",")
    profile = row["profile"]
    expected = row.get("card_model")
    count = profile.get("npu_count", len(devices))
    parallel = profile.get("tensor_parallel_size", len(devices))
    return (after.get("status") == "observed" and after.get("containerRemoved") is True
            and len(devices) == len(set(devices)) == count and before["tpSize"] == parallel
            and before.get("weightBytes", 0) > 0 and before["modelVariant"] == row.get("variant", "default")
            and all(before[key] == profile[key] for key in ("model", "connector", "engine"))
            and all(data.get("cardModels", {}).get(device) == (expected or before["cardModels"].get(device))
                    and data["cardModels"].get(device) not in (None, "unknown")
                    and data.get("freeHBMmb", {}).get(device, -1) >= row["min_free_hbm_mb"]
                    for data in (before, after) for device in devices))


def check(root, config, received=(), batch=None):
    rows = history(root)
    if batch:
        # Explicit historical verification still compares the immediately preceding real batch.
        start = next((i for i, (_, path, _) in enumerate(rows) if path.name == batch), len(rows))
        rows = rows[start:]
    if not rows:
        return dict(status="incomplete", reason="no-real-batch")
    _, folder, report = rows[0]
    result = dict(status="incomplete", batch=folder.name, caseStatus=report.get("caseStatus"),
                  phase=report.get("phase"))
    if len(rows) > 1:
        result["previousBatch"] = rows[1][1].name
    raw = config.read_bytes()
    cfg = plans.load(config, raw)
    mode = plans.execution_mode(cfg)
    result["mode"] = mode
    selected = nightly.matrix.enabled_cases(cfg)
    if report.get("exclusive", True) is not True or not cfg["defaults"].get("exclusive", True):
        return dict(result, reason="shared-npu")
    if not matching_scope(report, plans.configuration_digest(cfg, raw), mode, selected):
        return dict(result, reason="missing-or-conflicting-daily-scope")
    if len(selected) == 1:
        result["phase"] = report["cases"][selected[0]].get("phase", report.get("phase"))
    result["timerJournal"] = timer_matches(folder, report)
    result["notificationReceipt"] = receipt(folder, report)
    result["weLinkConfirmedByOperator"] = folder.name in received
    if (report.get("phase") != "finished" or report.get("caseStatus") != "passed"
            or report.get("status") != "passed" or report.get("exitCode") != 0
            or report.get("cleanupWarning") or report.get("rc", {}).get("status") not in {"not-applicable", "eligible", "published", "already-published"}
            or not 0 < report["started"] <= report.get("finished", 0)):
        return dict(result, reason="batch-not-passed-or-not-finished")
    try:
        cases = {}
        for name in selected:
            row = nightly.expand_case(cfg, name)
            entry = report["cases"][name]
            kind = nightly.matrix.artifact(name, row)
            package = report["candidates"][kind]
            repo = report["repositories"][kind]
            if (package["source_sha"] != report["source"] or repo["status"] != "ready"
                    or repo["version"] != package["version"] or repo["download"] != "verified"
                    or package["base"] != releases.release_base(kind, package["version"])
                    or (kind == "mooncake" and package["mooncake_sha"] != cfg["mooncake_sha"])):
                return dict(result, reason="candidate-mismatch", case=name)
            if entry.get("planSha256") != plans.digest(row["profile"]):
                return dict(result, reason="case-plan-mismatch", case=name)
            identifier = verify_case(folder, name, entry, package, kind=kind, mode=mode)
            commit = nightly.verify_runtime(Path(entry["session"]), name, row)
            if commit != entry["frameworkCommit"] or any(
                    item["framework"] != commit or item["runId"] == identifier for item in cases.values()):
                return dict(result, reason="framework-or-run-mismatch", case=name)
            cases[name] = dict(runId=identifier, framework=commit, artifact=kind,
                               source=package["source_sha"], image=row["image"], version=package["version"],
                               sha256=package["sha256"], resourcesReleased=resources_released(entry, row))
        result.update(cases=cases, evidenceVerified=True,
                      resourcesReleased=all(item["resourcesReleased"] for item in cases.values()))
        if len(cases) == 1:
            item = cases[selected[0]]
            result.update(item)
            if item["artifact"] == "wheel":
                result["wheelSha256"] = item["sha256"]
        result["recovery"] = recovery(rows[1] if len(rows) > 1 else None, report, received)
    except nightly.ERRORS as exc:
        return dict(result, reason="evidence-recheck-failed", errorType=type(exc).__name__)
    if report.get("downloadTlsVerified", True) is not True:
        return dict(result, reason="download-tls-exception")
    if (result["timerJournal"] and result["notificationReceipt"] and result["weLinkConfirmedByOperator"]
            and result["resourcesReleased"] and result["recovery"] == "confirmed"
            and report.get("serviceExitCode") == 0):
        result["status"] = "passed"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=SITE)
    parser.add_argument("--archive", type=Path, default=Path(output_paths(os.environ)["UCM_DAILY_ARCHIVE"]))
    parser.add_argument("--received", nargs="+", default=[], metavar="batch.ID",
                        help="Only batch IDs actually observed in WeLink by the operator")
    parser.add_argument("--batch", help="Recheck a named batch, default: most recent non-check run")
    parser.add_argument("--record", action="store_true", help="Save a separate report on full acceptance only")
    parser.add_argument("--check-drill", type=float, metavar="START_TIME")
    args = parser.parse_args()
    try:
        archive = args.archive.resolve(strict=True)
        if args.check_drill is not None:
            result = check_drill(archive, args.config, args.check_drill)
        else:
            result = check(archive, args.config, args.received, args.batch)
            if args.record and result["status"] == "passed":
                nightly.save(archive / result["batch"] / "acceptance.json", result)
                # Keep the original file for consumers of the one-case rollout.
                if len(result["cases"]) == 1:
                    nightly.save(archive / result["batch"] / "tc02-acceptance.json", result)
    except nightly.ERRORS as exc:
        result = dict(status="incomplete", reason="unavailable-evidence", errorType=type(exc).__name__)
    print(json.dumps(result, indent=2))
    return 0 if (result.get("status") == "passed"
                 or result.get("drill") == "expected-failure-confirmed") else 2


if __name__ == "__main__":
    sys.exit(main())
