"""Local service operation, including read-only replays. Never authorizes RC or formal acceptance."""
import workspace
import re

import execution_archive
import nightly
import scheduler_evidence as scheduler


def complete_scope(report):
    host = report.get("host") or {}
    names = report.get("enabledCases")
    return (host.get("os") == "Linux" and host.get("architecture") in {"arm64", "aarch64"}
            and report.get("mode") in ("script", "dsh")
            and isinstance(names, list) and names and names == report.get("scheduledCases")
            and len(set(names)) == len(names) and set(names) == set(report["cases"])
            and re.fullmatch("[a-f0-9]{64}", report.get("configurationSha256", "")) is not None
            and 0 < report["started"] <= report["finished"] <= report["deliveryFinished"])


def drill_matches(folder, report):
    """Require an intentional local failure, not just any unsuccessful service."""
    try:
        return (complete_scope(report) and report.get("drill") == "preflight"
                and report.get("phase") == "configuration" and report.get("status") == "incomplete"
                and report.get("error") == nightly.DRILL_REASON
                and report.get("exitCode") == report.get("serviceExitCode") == 2
                and all(row == nightly.blocked("configuration", nightly.DRILL_REASON)
                        for row in report["cases"].values())
                and report.get("notification") == {"policy": "off", "state": "disabled"}
                and not (folder / "notification.json").exists()
                and execution_archive.verify(folder, report) == "verified"
                and scheduler.journal_matches(folder, report, scheduler.DRILL))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def check_drill(history, config, started):
    if history and history[0][0] >= started:
        _, folder, report = history[0]
        if drill_matches(folder, report) and report["configurationSha256"] == nightly.plans.fingerprint(config):
            return dict(drill="expected-failure-confirmed", mode=report["mode"], batch=workspace.batch_id(folder),
                        notification="disabled", acceptance="pending")
    return dict(drill="incomplete", acceptance="pending")


def inspect(folder, report, review, history):
    """Use the last two non-check runs, including pinned runs. Never skip an intervening failure."""
    result = dict(result="unconfirmed", serviceJournal=False, timerJournal=False,
                  localRecovery="unconfirmed")
    try:
        if not complete_scope(report):
            return result
        matched = scheduler.journal_matches(folder, report)
        result.update(serviceJournal=matched,
                      timerJournal=scheduler.timer_matches(folder, report, verify=lambda *_: matched))
        scheduled = report.get("triggerKind") == "daily" or report["host"].get("triggerUnit")
        if not (matched and review["status"] == "verified"
                and report.get("phase") == "finished" and report.get("caseStatus") == report.get("status") == "passed"
                and scheduler.delivery_succeeded(report)
                and (not scheduled or result["timerJournal"])
                and set(report["enabledCases"]) == set(review["resourcesReleased"])):
            return result
        functional = set(review["functionalEvidence"])
        enabled = set(report["enabledCases"])
        if functional != enabled:
            # Only a verified, scheduled performance-only plan can substitute for
            # a missing functional probe in the service execution verdict.
            if (not functional < enabled or report.get("trial") is not False
                    or report.get("triggerKind") != "daily" or not result["timerJournal"]):
                return result
            for name in enabled - functional:
                states = review["testStatus"][name]
                measured = review["performanceEvidence"][name]
                if (not states or not set(states) <= {"external", "hbm"} or set(states) != set(measured)
                        or any(state != "passed" for state in states.values())):
                    return result
            result["functionalStatus"] = "partial" if functional else "disabled"
        elif review.get("testStatus"):
            result["functionalStatus"] = "passed"
        result["result"] = "passed"
        index = next((i for i, (_, path, _) in enumerate(history) if path == folder), None)
        if index is None or index + 1 >= len(history):
            return result
        _, previous, earlier = history[index + 1]
        result["previousBatch"] = workspace.batch_id(previous)
        if (drill_matches(previous, earlier) and earlier["deliveryFinished"] <= report["started"]
                and earlier["host"]["invocationId"] != report["host"]["invocationId"]
                and all(earlier.get(k) == report.get(k) for k in
                        ("configurationSha256", "mode", "enabledCases", "exclusive", "selection", "trial"))):
            result["localRecovery"] = "confirmed"
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return result
