"""A durable, independent execution verdict, before publication or notification."""
import hashlib
import json

import plans


def snapshot(report):
    fields = ("batch", "mode", "source", "configurationSha256", "artifactProvider", "trial",
              "enabledCases", "caseStatus", "cases", "candidates", "repositories")
    if report.get("archiveVersion") == 2:
        fields += ("archiveVersion", "started", "environment", "caseDefinitionsSha256", "deploymentSha256", "releasePolicy",
                   "releasePolicySha256", "releasePolicyError", "configured", "artifacts", "exclusive", "downloadTlsVerified",
                   "selection", "scheduledCases", "budget", "replayWheel", "trialGroup", "sharedHbm", "assignment", "instances")
    return {key: report[key] for key in fields if key in report}


def verify(folder, report):
    path = folder / "execution.json"
    if "archiveStatus" not in report:
        return "legacy" if not path.exists() else "incomplete"
    if (path.is_symlink() or report.get("archiveStatus") != "written"
            or report.get("archiveVersion", 1) not in (1, 2)):
        return "incomplete"
    try:
        if report.get("archiveVersion") == 2 and ("releasePolicy" in report or "releasePolicySha256" in report):
            if plans.digest(report["releasePolicy"]) != report["releasePolicySha256"]:
                return "incomplete"
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() == report["executionSha256"]:
            saved = json.loads(raw)
            current = snapshot(report)
            if saved == current:
                return "verified"
            # Early v2 batches did not bind the dynamic observation to the execution.
            # Keep them recognizable for inspection. Never replay an unsigned budget.
            if "sharedHbm" in current and current.get("exclusive") is False:
                del current["sharedHbm"]
                if saved == current:
                    return "legacy"
    except (KeyError, ValueError, TypeError, OSError):
        pass
    return "incomplete"


def record(folder, report, save):
    """Return False when the batch summary must still report an archive failure."""
    path = folder / "execution.json"
    try:
        report["archiveVersion"] = 2
        save(path, snapshot(report))
        report.update(archiveStatus="written", executionSha256=hashlib.sha256(path.read_bytes()).hexdigest())
        if verify(folder, report) == "verified":
            return True
    except (ValueError, TypeError, OSError):
        pass
    report["archiveStatus"] = "incomplete"
    return False
