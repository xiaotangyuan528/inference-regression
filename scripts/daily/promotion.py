"""Authorize one already-tested UCM Wheel. No rebuilding, retagging or stable release."""
from datetime import datetime
from http.client import HTTPException
import json
from pathlib import Path
import re
import subprocess
import urllib.request

import candidates
import delivery
from matrix import plans
import releases
from criteria import phases, valid_report
from evidence import document, verify_decisions

API = "https://api.github.com/repos/xiaotangyuan528/unified-cache-management/releases/"
MARKER = "<!-- kvclient-weekly-rc "
FAILURES = (HTTPException, OSError, KeyError, IndexError, TypeError, ValueError, subprocess.SubprocessError)


def verify_wheel_case(folder, name, row, wheel):
    """Re-read the trusted host's session index, assertions and actual package before approval."""
    if (row["status"] != "passed" or row["phase"] != "passed"
            or row["exitCode"] != 0 or row["processExit"] != 0):
        raise ValueError("Case did not pass")
    session = Path(row["session"])
    index = folder / name
    identifier = row["runId"]
    if (session.parent != folder.parent or session.is_symlink() or index.is_symlink()
            or not re.fullmatch(r"daily-dsh\.[A-Za-z0-9]{8}", session.name)
            or index.read_text().strip() != str(session)
            or not re.fullmatch("[0-9a-f-]{36}", identifier)
            or (session / "run-id").read_text().strip() != identifier
            or (session / "mode").read_text().strip() != "dsh"
            or (session / "exit-code").read_text().strip() != "0"):
        raise ValueError("Invalid DSH session index")
    detail = document(session / "daily-result.json")
    profile = document(session / "case.json")
    expected = document(folder / "plans" / name / "case.json")
    if (expected["id"] != name or plans.digest(expected) != row.get("planSha256")
            or expected["connector"] != "ucm"):
        raise ValueError("Untrusted case definition")
    image = row["resources"]["image"]
    if (detail["runId"] != identifier or detail["mode"] != "dsh" or detail["exitCode"] != 0
            or detail["status"] != "passed" or detail["phase"] != "passed"
            or profile["id"] != name or profile["connector"] != "ucm"
            or any(profile.get(key) != expected.get(key)
                   for key in ("engine", "model", "layerwise", "transfer_mode", "workflow", "acceptance",
                               "prompt", "verifier_sha256", "suite"))
            or not re.fullmatch("sha256:[0-9a-f]{64}", image)
            or (session / "image-id.txt").read_text().strip() != image):
        raise ValueError("Case or pinned image mismatch")
    run = session / identifier
    if row["decisionCount"] != verify_decisions(run, expected["workflow"]):
        raise ValueError("Changed DSH decision history")
    output = run / "output"
    for task in phases(expected):
        if not valid_report(document(output / task / "test-report.json"), name, task, expected):
            raise ValueError(f"Invalid {task} assertions")
    releases.verify_local("wheel", wheel, output)
    return identifier


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _github(path, token, payload=None):
    request = urllib.request.Request(
        API + path, method="GET" if payload is None else "PATCH",
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "kvclient-daily",
                 "Content-Type": "application/json", "Authorization": "Bearer " + token})
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=30) as response:
        body = json.loads(response.read(1024 * 1024))
    if not isinstance(body, dict):
        raise ValueError("Invalid GitHub release response")
    return body


def _check_release(remote, tag, wheel):
    if (remote["tag_name"] != tag or remote["draft"] is not False or remote["prerelease"] is not True
            or type(remote["id"]) is not int or remote["id"] <= 0):
        raise ValueError("Expected the public candidate prerelease")
    for name, digest in ((wheel["filename"], wheel["sha256"]), ("wheel-result.json", wheel["lock"])):
        assets = [a for a in remote["assets"] if a["name"] == name]
        if (len(assets) != 1 or assets[0]["state"] != "uploaded"
                or assets[0].get("digest") != "sha256:" + digest):
            raise ValueError("Remote asset digest missing or changed")


def publish(wheel, credential):
    """Mark the existing prerelease as verified. Never publish private logs or host paths."""
    version = wheel["version"]
    tag = releases.REPOS["wheel"][1] + version
    token = candidates.read_token(credential)
    if releases.read("wheel", version, wheel["source_sha"]) != wheel:
        raise ValueError("Candidate manifest changed after testing")
    remote = _github("tags/" + tag, token)
    _check_release(remote, tag, wheel)
    marker = MARKER + wheel["lock"] + " -->"
    body = remote["body"] or ""
    title = "KV Client Ascend " + version + " · Weekly RC"
    if MARKER in body:
        if marker not in body or remote["name"] != title:
            raise ValueError("Conflicting weekly release annotation")
        return "already-published"
    if remote["name"] != tag:
        raise ValueError("Candidate title was edited externally")
    notes = (body.rstrip() + "\n\n" + marker + "\n"
             "Weekly RC · UCM + KV Client (FAKE). All mandatory Wheel checks passed.\n\n"
             f"Source {wheel['source_sha']} · Wheel SHA-256 {wheel['sha256']}")
    updated = _github(str(remote["id"]), token, {"name": title, "body": notes, "prerelease": True})
    _check_release(updated, tag, wheel)
    if updated["id"] != remote["id"] or updated["name"] != title or marker not in updated["body"]:
        raise ValueError("GitHub did not confirm the weekly RC annotation")
    return "published"


def evaluate(folder, report, env, policy=None):
    """A Mooncake failure still fails the batch but cannot reject verified UCM evidence."""
    policy = policy or plans.rules()
    weekday = datetime.fromtimestamp(report["started"]).isoweekday()
    due = weekday == policy["weekday"]
    gate = dict(status="blocked", required=policy["wheel_required"], due=due, friday=weekday == 5, verified={})
    try:
        if (report["mode"] != "dsh" or report["phase"] != "rc-gate" or folder.name != report["batch"]
                or not set(policy["scope"]) <= set(report["enabledCases"])
                or set(report["cases"]) != set(report["enabledCases"])
                or not set(policy["scope"]) <= set(report["configured"])):
            raise ValueError("Full DSH batch required")
        wheel = report["candidates"].get("wheel")
        if not wheel or wheel["source_sha"] != report["source"]:
            raise ValueError("No Wheel for the selected source")
        if wheel["base"] != releases.release_base("wheel", wheel["version"]):
            raise ValueError("Unexpected Wheel source")
        gate.update(version=wheel["version"], sha256=wheel["sha256"], source=wheel["source_sha"])
        for name in policy["wheel_required"]:
            gate["checking"] = name
            run_id = verify_wheel_case(folder, name, report["cases"][name], wheel)
            if run_id in gate["verified"].values():
                raise ValueError("Duplicate run ID")
            gate["verified"][name] = run_id
        del gate["checking"]
    except FAILURES as exc:
        return dict(gate, error=delivery.problem(exc))
    if env.get("UCM_RC_PUBLISH") != "1" or not due:
        pending = "not-friday" if policy["weekday"] == 5 else "not-release-day"
        return dict(gate, status="eligible", reason="report-only" if due else pending)
    try:
        return dict(gate, status=publish(wheel, env.get("UCM_RC_TOKEN_FILE")))
    except FAILURES as exc:
        return dict(gate, status="error", error=delivery.problem(exc))
