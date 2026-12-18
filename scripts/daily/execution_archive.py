"""A durable, independent execution verdict, before publication or notification."""
import hashlib
import json


def snapshot(report):
    fields = ("batch", "mode", "source", "configurationSha256", "artifactProvider", "trial",
              "enabledCases", "caseStatus", "cases", "candidates", "repositories")
    return {key: report[key] for key in fields if key in report}


def verify(folder, report):
    path = folder / "execution.json"
    if "archiveStatus" not in report:
        return "legacy" if not path.exists() else "incomplete"
    if path.is_symlink() or report.get("archiveStatus") != "written":
        return "incomplete"
    try:
        raw = path.read_bytes()
        if (hashlib.sha256(raw).hexdigest() == report["executionSha256"]
                and json.loads(raw) == snapshot(report)):
            return "verified"
    except (KeyError, ValueError, OSError):
        pass
    return "incomplete"


def record(folder, report, save):
    """Return False when the batch summary must still report an archive failure."""
    path = folder / "execution.json"
    try:
        save(path, snapshot(report))
        report.update(archiveStatus="written", executionSha256=hashlib.sha256(path.read_bytes()).hexdigest())
        if verify(folder, report) == "verified":
            return True
    except (ValueError, TypeError, OSError):
        pass
    report["archiveStatus"] = "incomplete"
    return False
