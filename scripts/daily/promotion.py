"""Authorize one already-tested UCM Wheel. No rebuilding, retagging or stable release."""
import workspace
from datetime import datetime
from http.client import HTTPException
import json
import subprocess
import urllib.request

import candidates
import delivery
from matrix import plans
import releases
import execution_archive
from case_evidence import verify_case
from scenarios import invocations
from ascend_devices import verified_session_resources

def api_url():
    return "https://api.github.com/repos/" + candidates.SOURCES["owner"] + "/" + releases.repository("wheel")[0] + "/releases/"


MARKER = "<!-- kvclient-weekly-rc "
FAILURES = (HTTPException, OSError, KeyError, IndexError, TypeError, ValueError, subprocess.SubprocessError)


def verify_wheel_case(folder, name, row, wheel, *, mode="dsh"):
    profile = plans.read(folder / "plans" / name / "case.json")
    if not any(node.action == "readback" and node.engine_log.startswith("readback-engine")
               for node in invocations(profile)):
        raise ValueError("Wheel release requires cache write, restart and external readback")
    return verify_case(folder, name, row, wheel, kind="wheel", mode=mode)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _github(path, token, payload=None):
    request = urllib.request.Request(
        api_url() + path, method="GET" if payload is None else "PATCH",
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
    tag = releases.repository("wheel")[1] + version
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


def policy_snapshot(enabled):
    """Keep a malformed release policy from cancelling independent case execution."""
    try:
        policy = plans.rules()
        return dict(releasePolicy=policy, releasePolicySha256=plans.digest(policy),
                    missingReleaseCases=sorted(set(policy["wheel_required"]) - set(enabled)))
    except (KeyError, TypeError, ValueError, OSError) as exc:
        return dict(releasePolicyError=f"请检查 {plans.POLICY} ({type(exc).__name__})",
                    missingReleaseCases=None)


def exclusion(report, policy):
    """Same non-negotiable scope checks for automatic and direct evaluation."""
    if report.get("exclusive", True) is not True or "sharedHbm" in report:
        return "shared-npu"
    if report.get("trial") or report.get("replayWheel") is not None:
        return "trial"
    if (report.get("artifactProvider", "github") != "github"
            or any(p.get("source") != "github" for p in report.get("artifactPolicies", {}).values())):
        return "read-only-provider"
    if report.get("downloadTlsVerified", True) is not True:
        return "download-tls-exception"
    if report.get("mode") not in policy["eligible_modes"]:
        return "mode-policy"
    if not set(policy["wheel_required"]) <= set(report.get("enabledCases", ())):
        return "partial-scope"
    return None


def decide(folder, report, env, policy):
    if not policy or report.get("releasePolicyError"):
        return dict(status="blocked", reason="invalid-policy")
    reason = exclusion(report, policy)
    if reason:
        return dict(status="not-applicable", reason=reason, required=policy["wheel_required"])
    return evaluate(folder, report, env, policy)


def evaluate(folder, report, env, policy=None):
    """A Mooncake failure still fails the batch but cannot reject verified UCM evidence."""
    try:
        current = plans.rules()
    except (KeyError, TypeError, ValueError, OSError):
        return dict(status="blocked", reason="invalid-policy")
    if report.get("releasePolicyError"):
        return dict(status="blocked", reason="invalid-policy")
    policy = policy or current
    weekday = datetime.fromtimestamp(report["started"]).isoweekday()
    due = weekday == policy["weekday"]
    gate = dict(status="blocked", required=policy["wheel_required"], due=due, friday=weekday == 5, verified={})
    try:
        if (policy != current or report.get("releasePolicySha256") != plans.digest(policy)
                or report.get("releasePolicy") != policy):
            return dict(gate, reason="policy-changed")
        if (exclusion(report, policy) or execution_archive.verify(folder, report) != "verified"
                or report.get("archiveVersion") not in (2, 3)
                or report["phase"] != "rc-gate" or workspace.batch_id(folder) != report["batch"]
                or set(report["cases"]) != set(report["enabledCases"])
                or not set(policy["wheel_required"]) <= set(report["configured"])):
            raise ValueError("Complete Wheel scope with an eligible orchestration mode required")
        wheel = report["candidates"].get("wheel")
        if not wheel or wheel["source_sha"] != report["source"]:
            raise ValueError("No Wheel for the selected source")
        if wheel["base"] != releases.release_base("wheel", wheel["version"]):
            raise ValueError("Unexpected Wheel source")
        gate.update(version=wheel["version"], sha256=wheel["sha256"], source=wheel["source_sha"])
        for name in policy["wheel_required"]:
            gate["checking"] = name
            release = report["cases"][name].get("release", {})
            if (not isinstance(release, dict) or release.get("status") != "observed"
                    or release.get("containerRemoved") is not True):
                raise ValueError("Wheel case resource release could not be verified")
            run_id = verify_wheel_case(folder, name, report["cases"][name], wheel, mode=report["mode"])
            profile = plans.verify_snapshot(folder, name, report["cases"][name]["planSha256"])
            if not verified_session_resources(report["cases"][name], profile, True):
                raise ValueError("Wheel case has incomplete or inconsistent exclusive NPU evidence")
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
