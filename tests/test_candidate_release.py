"""Blue-only recovery with synthetic, non-executable ARM64 files and a fake GitHub API."""
import base64
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/daily"))
import candidate_release as cr
import delivery
import wheel_recovery as recovery

BUILD, SOURCE, MAIN = "1"*40, "2"*40, "3"*40
VERSION = "0.1.0rc9"
TAG = "kvclient-ascend-" + VERSION
FILENAME = cr.artifact_specs.WHEEL.filename.format(version=VERSION)


def archive(files):
    output = io.BytesIO()
    with ZipFile(output, "w") as z:
        for name, content in files.items():
            z.writestr(name, content)
    return output.getvalue()


def build(arch=183, source=SOURCE):
    headers = {f"ucm/{lib}": b"\x7fELF\x02\x01" + bytes(12) + arch.to_bytes(2, "little")
               for lib in cr.download.LIBRARIES}
    headers["test.dist-info/METADATA"] = "Name: uc-manager-kvclient-fake\nVersion: " + VERSION
    wheel = archive(headers)
    manifest = dict(platform="linux_aarch64", backend="FAKE", runtime="ascend", filename=FILENAME,
                    version=VERSION, source_sha=source, sha256=cr.sha(wheel))
    return archive({FILENAME: wheel, "wheel-result.json": json.dumps(manifest),
                    "SHA256SUMS": cr.sha(wheel) + "  " + FILENAME + "\n"})


class Host:
    def __init__(self):
        self.archive = build()
        self.dispatches = 0
        self.uploads = 0
        self.runs = []
        self.primary = []
        self.release = {}
        self.head = BUILD
        self.artifact_head = MAIN
        self.recipe = SOURCE

    def __call__(self, repo, path, method="GET", data=None, **kwargs):
        if path.startswith("/contents/"):
            name = path.split("?")[0][len("/contents/"):]
            source = ((Path(__file__).resolve().parents[1] / name).read_bytes().replace(b"\r\n", b"\n")
                      if name == recovery.WORKFLOW else f"  SDK_SHA: '{self.recipe}'\n".encode())
            return dict(path=name, encoding="base64", content=base64.b64encode(source).decode())
        if repo == cr.HARNESS:
            if path == "/git/ref/heads/main":
                return dict(object=dict(sha=MAIN))
            if path.endswith("/dispatches") and method == "POST":
                assert data["ref"] == "main" and data["inputs"]["build_sha"] == BUILD
                self.dispatches += 1
                return {}
            if path.endswith("/artifacts"):
                return dict(artifacts=[dict(id=80, name="kvclient-ascend-candidate", expired=False,
                                           workflow_run=dict(id=70, head_sha=self.artifact_head),
                                           digest="sha256:" + cr.sha(self.archive))])
            if path == "/actions/artifacts/80/zip":
                return self.archive
            if "/runs?" in path:
                return dict(workflow_runs=self.runs)
        assert repo == cr.fork()
        if "/runs?" in path:
            return dict(workflow_runs=self.primary)
        if path == "/git/ref/tags/" + TAG:
            return dict(ref="refs/tags/" + TAG, object=dict(sha=self.head, type="commit"))
        if path.startswith("/releases/tags/"):
            return None if self.release.get("draft", True) else self.release
        if path.startswith("/releases?"):
            return [self.release] if self.release else []
        if path == "/releases" and method == "POST":
            assert data["draft"] and data["prerelease"] and data["make_latest"] == "false"
            self.release = dict(data, id=5, assets=[])
            return self.release
        if method == "POST" and path.startswith("/releases/5/assets?"):
            row = dict(name=path.split("=")[-1], size=len(data), digest="sha256:" + cr.sha(data), state="uploaded")
            self.release["assets"].append(row)
            self.uploads += 1
            return row
        if path == "/releases/5/assets":
            return self.release["assets"]
        if path == "/releases/5" and method == "PATCH":
            assert len(self.release["assets"]) == 3 and data == dict(draft=False, prerelease=True, make_latest="false")
            self.release.update(data)
            return self.release
        raise AssertionError((repo, path, method))


class Recovery(unittest.TestCase):
    def setUp(self):
        self.api = Host()
        self.recovery = recovery.Recovery(None)
        self.recovery.api = self.api
        self.record = dict(version=VERSION, source=SOURCE)

    def fill(self):
        self.api.runs.append(dict(display_title=f"{TAG} / {BUILD} / {SOURCE}", head_sha=MAIN,
                                  head_repository=dict(full_name=cr.HARNESS), path=recovery.WORKFLOW,
                                  head_branch="main", status="completed", conclusion="success",
                                  event="workflow_dispatch", id=70))

    def test_no_trigger_then_one_build_reuses_partial_draft_and_published_candidate(self):
        self.recovery.tick(self.record)
        self.recovery.tick(self.record)
        self.assertEqual(self.api.dispatches, 1)
        self.fill()
        self.recovery.tick(self.record)
        self.assertTrue(self.recovery.completed)
        self.assertFalse(self.api.release["draft"])
        self.assertEqual(self.api.uploads, 3)
        self.api.release["draft"] = True
        self.api.release["assets"].pop()
        for _ in range(2):
            restarted = recovery.Recovery(None)
            restarted.api = self.api
            restarted.tick(self.record)
        self.assertEqual(self.api.uploads, 4)
        self.api.release["assets"][0]["digest"] = "wrong"
        with self.assertRaisesRegex(ValueError, "asset"):
            restarted.completed = False
            restarted.tick(self.record)

    def test_missing_push_dispatches_existing_tag_only_once(self):
        self.assertTrue(self.recovery.matches(VERSION, SOURCE))
        self.recovery.supports_dispatch = True
        with patch.object(self.recovery, "api", wraps=self.api) as api:
            api.side_effect = lambda *a, **kw: {} if a[0] == cr.fork() and a[1].endswith("/dispatches") else self.api(*a, **kw)
            self.recovery.tick(self.record)
            self.recovery.tick(self.record)
            attempts = [c.args for c in api.call_args_list if c.args[1].endswith("/dispatches")]
            self.assertEqual(attempts, [(cr.fork(), "/actions/workflows/kvclient-ascend-candidate.yml/dispatches",
                                         "POST", dict(ref=TAG, inputs=dict(build_sha=BUILD, sdk_sha=SOURCE)))])
            self.assertEqual(self.record["primaryDispatch"], "accepted")
            self.api.primary = [dict(event="workflow_dispatch", head_branch=TAG, head_sha=BUILD,
                                     id=84, conclusion="cancelled")]
            with self.assertRaisesRegex(ValueError, "failed"):
                self.recovery.tick(self.record)
            self.assertEqual(self.record["primaryEvent"], "workflow_dispatch")
            self.assertEqual(self.api.dispatches, 0)

    def test_explicit_422_is_classified_and_late_primary_blocks_duplicate_delivery(self):
        def response(code, message):
            return HTTPError("test", code, "", {}, io.BytesIO(json.dumps(dict(message=message)).encode()))
        reason = "Actions has been disabled for this repository."
        self.assertEqual(cr.dispatch_reason(response(422, reason)), "actions-disabled")
        self.assertIsNone(cr.dispatch_reason(response(403, reason)))
        self.assertIsNone(cr.dispatch_reason(response(422, "Invalid user input")))
        self.assertTrue(self.recovery.matches(VERSION, SOURCE))
        self.recovery.supports_dispatch = True
        def disabled(*args, **kwargs):
            if args[0] == cr.fork() and args[1].endswith("/dispatches"):
                raise cr.DispatchUnavailable("actions-disabled")
            return self.api(*args, **kwargs)
        self.recovery.api = disabled
        self.recovery.tick(self.record)
        self.assertEqual((self.record["primaryUnavailable"], self.api.dispatches), ("actions-disabled", 1))
        self.fill()
        with patch.object(self.recovery, "primary", side_effect=[None, {"id": 13}]):
            with self.assertRaisesRegex(ValueError, "primary workflow"):
                self.recovery.tick(self.record)
        self.assertEqual(self.api.uploads, 0)

    def test_pending_failed_or_cancelled_primary_never_dispatches_another_build(self):
        for conclusion in (None, "success", "failure", "cancelled"):
            self.api.primary = [dict(head_branch=TAG, head_sha=BUILD, id=83, conclusion=conclusion)]
            if conclusion in ("failure", "cancelled"):
                with self.assertRaisesRegex(ValueError, "failed"):
                    self.recovery.tick(self.record)
            else:
                self.recovery.tick(self.record)
        self.assertEqual(self.api.dispatches, 0)

    def test_wrong_source_or_commit_cannot_be_published(self):
        self.fill()
        self.api.recipe = MAIN
        self.assertFalse(self.recovery.matches(VERSION, SOURCE))
        with self.assertRaisesRegex(ValueError, 'source mismatch'):
            self.recovery.tick(self.record)
        self.api.recipe = SOURCE
        self.assertTrue(self.recovery.matches(VERSION, SOURCE))
        self.api.artifact_head = SOURCE
        with self.assertRaisesRegex(ValueError, "provenance"):
            self.recovery.tick(self.record)
        self.api.artifact_head = MAIN
        self.api.head = MAIN
        with self.assertRaisesRegex(ValueError, "tag changed"):
            self.recovery.tick(self.record)
        self.assertFalse(self.api.release)

    def test_archive_requires_validated_identity_and_arm64(self):
        for raw in (build(62), build(source=MAIN), archive({"../oops": b""}), b"x"):
            with self.assertRaises(ValueError):
                cr.validated_files(raw, "sha256:" + cr.sha(raw), VERSION, SOURCE)
        with self.assertRaisesRegex(ValueError, "digest"):
            cr.validated_files(build(), "sha256:bad", VERSION, SOURCE)

    def test_resume_tag_with_no_local_marker_then_verify_public_manifest(self):
        self.fill()
        def read(*args, **kwargs):
            if self.api.release and not self.api.release["draft"]:
                row, = [a for a in self.api.release["assets"] if a["name"] == "wheel-result.json"]
                return dict(lock=row["digest"][7:], source_sha=SOURCE)
            raise HTTPError("test", 404, "absent", {}, None)
        with (patch.object(recovery, "GitHub", return_value=self.api), patch.object(recovery, "GRACE", 0),
              patch.object(delivery.candidates, "develop", return_value=SOURCE),
              patch.object(delivery.releases, "versions", return_value=[VERSION]),
              patch.object(delivery.releases, "read", side_effect=read),
              patch.object(delivery.candidates, "trigger") as push):
            result = delivery.resolve(["wheel"], MAIN, auto=True, credential=cr.candidates.LOCAL_GIT)
            push.assert_not_called()
        self.assertTrue(result["repositories"]["wheel"]["resumedTag"])
        self.assertEqual(result["candidates"]["wheel"]["source_sha"], SOURCE)
        self.assertFalse(self.api.dispatches)

    def test_unexpected_producer_error_is_isolated_without_leaking_details(self):
        def run(kind, *_):
            if kind == "mooncake":
                raise RuntimeError("token=private")
            return dict(status="ready"), dict(source_sha=SOURCE)
        with patch.object(delivery.candidates, "develop", return_value=SOURCE), patch.object(delivery, "_one", run):
            result = delivery.resolve(["wheel", "mooncake"], MAIN)
        self.assertNotIn("private", str(result))
        self.assertEqual(set(result["candidates"]), {"wheel"})
        self.assertEqual(result["repositories"]["mooncake"]["phase"], "producer")
