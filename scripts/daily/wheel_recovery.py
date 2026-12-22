"""Recover a missing candidate on the blue producer. No recovery API exists on read-only sites."""
import base64
from urllib.parse import quote
from pathlib import Path
import re

from candidate_release import DispatchUnavailable, GitHub, HARNESS, fork, require, tag_commit, publish
import candidates
import releases

JOB = "kvclient-wheel-recovery.yml"
BRANCH = candidates.SOURCES["harness"]["branch"]
WORKFLOW = ".github/workflows/" + JOB
GRACE = 90


def content(api, repo, path, revision):
    raw = api(repo, f"/contents/{path}?ref={candidates.pin(revision)}")
    require(raw["encoding"] == "base64" and raw["path"] == path, "Unexpected GitHub file")
    return base64.b64decode(raw["content"])


class Recovery:
    """One attempt per immutable tag. Reuse an in-flight job across producer restarts."""
    def __init__(self, credential):
        self.api = GitHub(credential)
        self.fork_requested = False
        self.dispatched = False
        self.completed = False

    def matches(self, version, source):
        require(re.fullmatch(r"\d+\.\d+\.\d+rc\d+", version), "Invalid recovery version")
        self.version = None
        self.tag = releases.repository("wheel")[1] + version
        self.source = candidates.pin(source)
        self.build = tag_commit(self.api, self.tag)
        self.title = f"{self.tag} / {self.build} / {self.source}"
        path = ".github/workflows/" + candidates.target("wheel")[2] + ".yml"
        recipe = content(self.api, fork(), path, self.build)
        if re.findall(rb"^  SDK_SHA: '([a-f0-9]{40})'$", recipe, re.M) != [source.encode()]:
            return False
        self.supports_dispatch = b"  workflow_dispatch:" in recipe.splitlines()
        self.version = version
        return True

    def primary(self):
        workflow = candidates.target("wheel")[2] + ".yml"
        runs = self.api(fork(), f"/actions/workflows/{workflow}/runs?head_sha={self.build}&per_page=100")
        # Include dispatches after a publisher restart. Never attribute a branch run to a tag.
        tagged = [r for r in runs["workflow_runs"] if r["head_branch"] == self.tag
                  and r["head_sha"] == self.build and r.get("event", "push") in ("push", "workflow_dispatch")]
        return next((r for r in tagged if r["conclusion"] not in (None, "success")),
                    tagged[0] if tagged else None)

    def request_primary(self, record):
        """Dispatch only the pre-existing immutable tag, never a deployment branch."""
        if self.fork_requested:
            return True
        if not self.supports_dispatch:
            return False
        workflow = candidates.target("wheel")[2] + ".yml"
        require(tag_commit(self.api, self.tag) == self.build, "Candidate tag changed")
        try:
            self.api(fork(), f"/actions/workflows/{workflow}/dispatches", "POST", dict(
                ref=self.tag, inputs=dict(build_sha=self.build, sdk_sha=self.source)))
        except DispatchUnavailable as exc:
            record["primaryUnavailable"] = str(exc)
            self.supports_dispatch = False
            print(f"{self.tag}: Fork {exc}. Checking independent build.", flush=True)
            return False
        record["primaryDispatch"] = "accepted"
        self.fork_requested = True
        print(f"{self.tag}: Fork accepted dispatch, waiting for the tagged build.", flush=True)
        return True

    def verify_workflow(self, revision):
        expected = (Path(__file__).resolve().parents[2] / WORKFLOW).read_bytes().replace(b"\r\n", b"\n")
        require(content(self.api, HARNESS, WORKFLOW, revision) == expected,
                "Recovery workflow differs from the reviewed template")

    def tick(self, record):
        if self.completed:
            return
        if getattr(self, "version", None) != record["version"] or self.source != record["source"]:
            require(self.matches(record["version"], record["source"]), "Build tag source mismatch")
        primary = self.primary()
        if primary:
            record["primaryRun"] = primary["id"]
            record["primaryEvent"] = primary.get("event", "push")
            require(primary["conclusion"] in (None, "success"),
                    "Original candidate workflow failed. Inspect the recorded run before retrying")
            return  # Never bypass a failed, cancelled or still-publishing primary build.
        endpoint = "/actions/workflows/" + JOB
        runs = self.api(HARNESS, endpoint + f"/runs?branch={quote(BRANCH, safe='')}&event=workflow_dispatch&per_page=100")
        matching = [r for r in runs["workflow_runs"] if r["display_title"] == self.title
                    and r["event"] == "workflow_dispatch" and r["head_branch"] == BRANCH
                    and r["path"] == WORKFLOW and r["head_repository"]["full_name"] == HARNESS]
        if not matching:
            if self.dispatched or self.request_primary(record):
                return
            revision = self.api(HARNESS, "/git/ref/heads/" + BRANCH)["object"]["sha"]
            self.verify_workflow(revision)
            self.api(HARNESS, endpoint + "/dispatches", "POST", dict(
                ref=BRANCH, inputs=dict(version=self.version, build_sha=self.build, sdk_sha=self.source)))
            self.dispatched = True
            print(f"{self.tag}: independent ARM64 build requested.", flush=True)
            record["recovery"] = "requested"
            return
        run = max(matching, key=lambda r: int(r["id"]))
        if record.get("recoveryRun") != run["id"]:
            print(f"{self.tag}: https://github.com/{HARNESS}/actions/runs/{int(run['id'])}", flush=True)
        record.update(recovery="building", recoveryRun=run["id"])
        if run["status"] != "completed":
            return
        require(run["conclusion"] == "success", "Recovery build did not succeed")
        self.verify_workflow(run["head_sha"])
        archive = self.api(HARNESS, "/actions/runs/" + str(int(run["id"])) + "/artifacts")
        artifacts = [a for a in archive["artifacts"] if a["name"] == candidates.target("wheel")[2]]
        require(len(artifacts) == 1, "Missing or ambiguous Wheel build output")
        artifact = artifacts[0]
        require(not artifact["expired"] and artifact["workflow_run"]["id"] == run["id"]
                and artifact["workflow_run"]["head_sha"] == run["head_sha"], "Invalid recovery provenance")
        raw = self.api(HARNESS, "/actions/artifacts/" + str(int(artifact["id"])) + "/zip")
        require(not self.primary(), "A primary workflow started during recovery. Review its result")
        record["recoveredManifest"] = publish(self.api, self.version, self.source, self.build,
                                              run["id"], raw, artifact["digest"])
        record["recovery"] = "published"
        self.completed = True
