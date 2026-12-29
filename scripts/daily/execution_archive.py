"""A durable, independent execution verdict, before publication or notification."""
import hashlib
import json

import plans
import workspace


def snapshot(report):
    fields = ("batch", "mode", "source", "configurationSha256", "artifactProvider", "trial",
              "enabledCases", "caseStatus", "cases", "candidates", "repositories")
    if report.get("archiveVersion") in (2, 3):
        fields += ("archiveVersion", "started", "environment", "caseDefinitionsSha256", "deploymentSha256", "releasePolicy",
                   "releasePolicySha256", "releasePolicyError", "configured", "artifacts", "exclusive", "downloadTlsVerified",
                   "selection", "scheduledCases", "budget", "replayWheel", "trialGroup", "sharedHbm", "assignment", "instances")
    if report.get("archiveVersion") == 3:
        fields += ("triggerKind", "businessDate", "selectionClock", "artifactPolicies", "sources",
                   "executionOrder", "executionPolicy", "caseReports", "host", "performance", "disabledTests",
                   "trialOnly", "profileSet")
    return {key: report[key] for key in fields if key in report}


def verify(folder, report):
    path = folder / "execution.json"
    if "archiveStatus" not in report:
        return "legacy" if not path.exists() else "incomplete"
    version = report.get("archiveVersion", 1)
    if (not workspace.safe(path) or report.get("archiveStatus") != "written"
            or type(version) is not int or version not in (1, 2, 3)
            or (version == 3 and bool(workspace.dated(folder)) != ("caseReports" in report))):
        return "incomplete"
    try:
        if report.get("archiveVersion") in (2, 3) and ("releasePolicy" in report or "releasePolicySha256" in report):
            if plans.digest(report["releasePolicy"]) != report["releasePolicySha256"]:
                return "incomplete"
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() == report["executionSha256"]:
            saved = json.loads(raw)
            current = snapshot(report)
            if plans.digest(saved) == plans.digest(current):
                if report.get("archiveVersion") == 3 and workspace.dated(folder):
                    stamp = workspace.dated(folder)
                    if (folder.parent.name.replace("-", "") != report.get("businessDate")
                            or workspace.batch_id(folder) != report["batch"] or stamp[1] != report["triggerKind"]):
                        return "incomplete"
                    if not verify_reports(folder, report):
                        return "incomplete"
                return "verified"
            # Early v2 batches did not bind the dynamic observation to the execution.
            # Keep them recognizable for inspection. Never replay an unsigned budget.
            if report.get("archiveVersion") == 2 and "sharedHbm" in current and current.get("exclusive") is False:
                del current["sharedHbm"]
                if plans.digest(saved) == plans.digest(current):
                    return "legacy"
    except (KeyError, ValueError, TypeError, AttributeError, OSError, RecursionError, OverflowError):
        pass
    return "incomplete"


def case_report(report, name):
    row = report["cases"][name]
    kind = report.get("artifacts", {}).get(name)
    binding = report.get("candidates", {}).get(kind, {})
    return dict(batch=report["batch"], case=name, mode=report["mode"], result=row, artifact=kind,
                input={k: binding[k] for k in ("version", "source_sha", "sha256", "lock") if k in binding})


def write_reports(folder, report, save):
    """The summary survives even if an individual case directory cannot be created or written."""
    report["caseReports"] = {}
    for name, row in report["cases"].items():
        try:
            case = workspace.prepare_case(folder, name)
            path = case / "report.json"
            save(path, case_report(report, name))
            report["caseReports"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
        except (ValueError, TypeError, OSError, KeyError, AttributeError, RecursionError) as exc:
            detail = dict(phase="case-archive", error=type(exc).__name__)
            row.setdefault("secondaryErrors", []).append(detail)
            if row.get("exitCode") == 0:
                row.update(workflowStatus=row["status"], phase="case-archive", status="incomplete",
                           error="写入用例报告失败", exitCode=2)


def verify_reports(folder, report):
    ids = report["caseReports"]
    for name, row in report["cases"].items():
        if (name not in ids and row.get("status") != "passed"
                and any(i.get("phase") == "case-archive" for i in row.get("secondaryErrors", []))):
            continue
        path = workspace.case_folder(folder, name) / "report.json"
        if not workspace.safe(path) or not path.is_file():
            return False
        raw = path.read_bytes()
        if (hashlib.sha256(raw).hexdigest() != ids[name]
                or plans.digest(json.loads(raw)) != plans.digest(case_report(report, name))):
            return False
    return set(ids) <= set(report["cases"])


def record(folder, report, save):
    """Return False when the batch summary must still report an archive failure."""
    path = folder / "execution.json"
    try:
        report["archiveVersion"] = 3 if "artifactPolicies" in report else 2
        save(path, snapshot(report))
        report.update(archiveStatus="written", executionSha256=hashlib.sha256(path.read_bytes()).hexdigest())
        if verify(folder, report) == "verified":
            return True
    except (ValueError, TypeError, OSError):
        pass
    report["archiveStatus"] = "incomplete"
    return False
