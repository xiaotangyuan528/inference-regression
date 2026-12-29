"""A2 acceptance without changes to the original evidence. Recheck real batch evidence, systemd attribution and delivery separately."""
import workspace
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

import nightly
from ascend_devices import card_family_matches, valid_observations
import execution_archive
import input_evidence
import input_policy
import trial_budget
from case_evidence import verify_case
from host_paths import SITE, report_location
import releases
from evidence import document
import plans

import notification_channels as channels
import scheduler_evidence as scheduler
from scheduler_evidence import DRILL, TIMER, journal_matches


def timer_matches(folder, report):
    return scheduler.timer_matches(folder, report, verify=journal_matches)


def receipt(folder, report):
    try:
        return channels.receipt_matches(folder, report, document(folder / "notification.json"))
    except (OSError, ValueError, TypeError, KeyError):
        return False


def history(root, *, include_trials=False):
    """Keep the most recent real run, even if incomplete. Never cherry-pick an older success."""
    rows = []
    for folder in workspace.folders(root):
        if not folder.is_dir() or folder.is_symlink() or (folder / "summary.json").is_symlink():
            continue
        try:
            stamp = workspace.dated(folder)
            if stamp and (stamp[1] in ("check", "build") or (not include_trials and stamp[1] == "trial")):
                continue
            report = document(folder / "summary.json")
            if report.get("mode") == "check" or (not include_trials and
                    (report.get("trial") or report.get("replayWheel") is not None)):
                continue
            if report["batch"] != workspace.batch_id(folder) or not isinstance(report["started"], (int, float)):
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
    return "confirmed" if workspace.batch_id(folder) in received else "failure-delivery-unconfirmed"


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
            return dict(drill="expected-failure-confirmed", mode=mode, batch=workspace.batch_id(folder),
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
    return (valid_observations(before, after, devices, profile.get("npu_policy", {}), row["min_free_hbm_mb"])
            and ("shared_hbm" not in row or set(before["totalHBMmb"].values()) == {row["shared_hbm"]["totalMiB"]})
            and len(devices) == len(set(devices)) == count and before["tpSize"] == parallel
            and before.get("dpSize", 1) == profile.get("data_parallel_size", 1)
            and parallel * profile.get("data_parallel_size", 1) == count
            and before.get("weightBytes", 0) > 0 and before["modelVariant"] == row.get("variant", "default")
            and all(before[key] == profile[key] for key in ("model", "connector", "engine"))
            and all(card_family_matches(data.get("cardModels", {}), row) for data in (before, after))
            and all(data.get("cardModels", {}).get(device) == (expected or before["cardModels"].get(device))
                    and data["cardModels"].get(device) not in (None, "unknown")
                    for data in (before, after) for device in devices))


def check(root, config, received=(), batch=None):
    rows = history(root)
    if batch and sum(workspace.batch_id(p) == batch for _, p, _ in rows) > 1:
        return dict(status="incomplete", reason="ambiguous-batch")
    if batch:
        # Explicit historical verification still compares the immediately preceding real batch.
        start = next((i for i, (_, path, _) in enumerate(rows) if workspace.batch_id(path) == batch), len(rows))
        rows = rows[start:]
    if not rows:
        return dict(status="incomplete", reason="no-real-batch")
    _, folder, report = rows[0]
    if sum(workspace.batch_id(p) == workspace.batch_id(folder) for _, p, _ in rows) != 1:
        return dict(status="incomplete", reason="ambiguous-batch")
    result = dict(status="incomplete", batch=workspace.batch_id(folder), caseStatus=report.get("caseStatus"),
                  phase=report.get("phase"))
    if len(rows) > 1:
        result["previousBatch"] = workspace.batch_id(rows[1][1])
    raw = config.read_bytes()
    cfg = plans.load(config, raw)
    mode = plans.execution_mode(cfg)
    result["mode"] = mode
    selected = nightly.matrix.enabled_cases(cfg)
    exclusive = cfg["defaults"].get("exclusive", True)
    shared = report.get("exclusive", True) is not True or not exclusive
    result["resourcePolicy"] = "shared" if shared else "exclusive"
    if (report.get("exclusive", True) is not exclusive
            or not matching_scope(report, plans.configuration_digest(cfg, raw), mode, selected)):
        return dict(result, reason="shared-npu" if shared else "missing-or-conflicting-daily-scope")
    if len(selected) == 1:
        result["phase"] = report["cases"][selected[0]].get("phase", report.get("phase"))
    result["archiveStatus"] = execution_archive.verify(folder, report)
    result["timerJournal"] = timer_matches(folder, report)
    result["notificationReceipt"] = receipt(folder, report)
    result["notificationChannel"] = report.get("notificationChannel", "xiaoluban")
    result["notificationState"] = report.get("notification", {}).get("state", "unknown")
    result["confirmedByOperator"] = workspace.batch_id(folder) in received
    if result["notificationChannel"] == "xiaoluban":
        result["weLinkConfirmedByOperator"] = result["confirmedByOperator"]
    result["scheduleEvidence"] = "verified" if result["timerJournal"] else "unconfirmed"
    if (report.get("phase") != "finished" or report.get("caseStatus") != "passed"
            or report.get("status") != "passed" or report.get("exitCode") != 0
            or report.get("cleanupWarning") or report.get("rc", {}).get("status") not in {"not-applicable", "eligible", "published", "already-published"}
            or not 0 < report["started"] <= report.get("finished", 0)):
        return dict(result, reason="batch-not-passed-or-not-finished")
    try:
        cases = {}
        budgets = report.get("sharedHbm", {})
        if "sharedHbm" in report and (not shared or result["archiveStatus"] != "verified"
                                      or not isinstance(budgets, dict) or not set(budgets) <= set(selected)):
            return dict(result, reason="execution-archive-incomplete")
        for name in selected:
            kind = nightly.matrix.artifact(name, cfg["cases"][name])
            policy = input_policy.resolve(kind, cfg, os.environ)
            row = nightly.expand_case(cfg, name, master_policy=policy.get("master"))
            if name in budgets:
                row = trial_budget.replay(row, budgets[name])
            entry = report["cases"][name]
            try:
                package = input_evidence.verify(report, name, kind, cfg=cfg, env=os.environ)
            except (ValueError, KeyError, TypeError):
                return dict(result, reason="candidate-mismatch", case=name)
            if entry.get("planSha256") != plans.digest(row["profile"]):
                return dict(result, reason="case-plan-mismatch", case=name)
            perf = row["profile"].get("performance")
            if perf is not None and perf.get("functional") is not True:
                return dict(result, reason="functional-test-disabled", functionalStatus="disabled", case=name)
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
        result["functionalStatus"] = "passed"
        result["executionStatus"] = "passed" if result["resourcesReleased"] else "incomplete"
        result["recovery"] = recovery(rows[1] if len(rows) > 1 else None, report, received)
    except nightly.ERRORS as exc:
        return dict(result, reason="evidence-recheck-failed", errorType=type(exc).__name__)
    if result["archiveStatus"] == "incomplete":
        return dict(result, reason="execution-archive-incomplete")
    if shared:
        return dict(result, reason="shared-npu")
    if report.get("downloadTlsVerified", True) is not True:
        return dict(result, reason="download-tls-exception")
    if (result["timerJournal"] and result["notificationReceipt"] and result["confirmedByOperator"]
            and result["resourcesReleased"] and result["recovery"] == "confirmed"
            and report.get("serviceExitCode") == 0):
        result["status"] = "passed"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=SITE)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--received", nargs="+", default=[], metavar="batch.ID",
                        help="Only batch IDs actually received by the operator")
    parser.add_argument("--batch", help="Recheck a named batch, default: most recent non-check run")
    parser.add_argument("--record", action="store_true", help="Save a separate report on full acceptance only")
    drills = parser.add_mutually_exclusive_group()
    drills.add_argument("--check-drill", type=float, metavar="START_TIME")
    drills.add_argument("--check-local-drill", type=float, metavar="START_TIME")
    args = parser.parse_args()
    try:
        archive = args.archive or report_location(os.environ, args.config)
        if not workspace.safe(archive) or not archive.is_dir():
            raise ValueError("报告路径不可用")
        if args.check_local_drill is not None:
            from service_review import check_drill as check_local
            result = check_local(history(archive, include_trials=True), args.config, args.check_local_drill)
        elif args.check_drill is not None:
            result = check_drill(archive, args.config, args.check_drill)
        else:
            result = check(archive, args.config, args.received, args.batch)
            if args.record and result["status"] == "passed":
                target = workspace.find(archive, result["batch"])
                nightly.save(target / "acceptance.json", result)
                # Keep the original file for consumers of the one-case rollout.
                if len(result["cases"]) == 1:
                    nightly.save(target / "tc02-acceptance.json", result)
    except nightly.ERRORS as exc:
        result = dict(status="incomplete", reason="unavailable-evidence", errorType=type(exc).__name__)
    print(json.dumps(result, indent=2))
    return 0 if (result.get("status") == "passed"
                 or result.get("drill") == "expected-failure-confirmed") else 2


if __name__ == "__main__":
    sys.exit(main())
