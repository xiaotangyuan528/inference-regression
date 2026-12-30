"""Physical ownership and read compatibility across deployments and business dates."""
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts/daily"), str(ROOT / "tasks/daily")]
import nightly
import audit
import batch_view
import host_paths
import nightly_timer
import tc02_acceptance
import tc02_site
import workspace


class Layout(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.layout = workspace.resolved({}, {"root": str(self.root)})
        self.archive = self.layout.archive
        self.epoch = datetime(2026, 12, 25, 23, 59, 59, tzinfo=workspace.BEIJING).timestamp()

    def summary(self, folder, started, **extra):
        doc = dict(batch=workspace.batch_id(folder), started=started, mode="script",
                   finished=started+1, status="passed")
        nightly.save(folder / "summary.json", dict(doc, **extra))

    def test_global_workspace_and_partial_site_override_resolve_identically(self):
        config = self.root / "site.json"
        defaults = self.root / "defaults.json"
        template = nightly.plans.read(nightly.plans.DEFAULT)
        nightly.save(defaults, dict(template, workspace=dict(root=str(self.root), name="global")))
        site = json.loads((ROOT / "config/trials/a5-assembly.json").read_bytes())
        nightly.save(config, dict(site, workspace=dict(name="station")))
        expected = self.root / "station"
        with patch.object(nightly.plans, "DEFAULT", defaults):
            spec = nightly.plans.merged_setting(nightly.plans.read(config), "workspace")
            self.assertEqual(spec, nightly.plans.load(config)["workspace"])
            self.assertEqual(host_paths.report_location({}, config), expected)
            self.assertEqual(workspace.resolved({}, spec).archive, expected)
            nightly.save(config, dict(site, workspace=None))
            with self.assertRaisesRegex(ValueError, "workspace"):
                host_paths.report_location({}, config)
        self.assertFalse(expected.exists())

    def test_preview_respects_site_workspace_and_has_no_side_effects(self):
        self.assertEqual(workspace.resolved({}).work, Path("/home/kvclient-daily"))
        config = self.root / "site.json"
        spec = dict(root=str(self.root), name="station-6")
        site = json.loads((ROOT / "config/trials/a5-assembly.json").read_bytes())
        nightly.save(config, dict(site, workspace=spec))
        env = dict(UCM_DOCKER_WORK_ROOT="/home/old", UCM_DAILY_ARCHIVE="/home/old/reports/ucm-daily")
        stream = StringIO()
        with redirect_stdout(stream):
            self.assertEqual(nightly.preview(config, env=env), 0)
        plan = json.loads(stream.getvalue())
        expected = self.root / "station-6"
        self.assertEqual(plan["workspace"]["work"], str(expected))
        self.assertEqual(plan["workspace"]["archive"], str(expected))
        self.assertEqual(host_paths.report_location(env, config), expected)
        self.assertEqual(tc02_site.output_defaults(dict(workspace=spec))["UCM_DOCKER_WORK_ROOT"], str(expected))
        self.assertEqual(plan["artifactProvider"], "mixed")
        self.assertEqual(plan["budget"]["configuredSeconds"], 46800)
        self.assertFalse(expected.exists())
        env["UCM_DAILY_ARCHIVE"] = str(self.root / "external")
        self.assertEqual(host_paths.report_location(env, config), self.root / "external")
        with patch.dict(os.environ, UCM_INSTALL_WORK_ROOT=str(self.root / "other")), self.assertRaises(ValueError):
            tc02_site.output_defaults(dict(workspace=spec))

    def test_pending_delivery_is_not_shown_as_a_finished_success(self):
        folder = self.layout.create("daily", self.epoch)
        self.summary(folder, self.epoch, phase="finished", caseStatus="passed", exitCode=0,
                     notification=dict(policy="off", state="pending"))
        with redirect_stdout(StringIO()) as output:
            batch_view.status(folder, batch_view.summary(folder))
        self.assertIn("服务未确认", output.getvalue())
        self.assertIn("用例=passed", output.getvalue())
        self.assertNotIn("finished  passed", output.getvalue())

    def test_broken_latest_summary_cannot_hide_behind_an_earlier_pass(self):
        old = self.layout.create("daily", self.epoch - 120)
        self.summary(old, self.epoch + 8 * 3600)
        latest = self.layout.create("daily", self.epoch)
        path = latest / "summary.json"
        for content in (None, "{", "{}", json.dumps(dict(batch=workspace.batch_id(latest), started=True))):
            if content is not None:
                path.write_text(content)
            with self.subTest(content=content), self.assertRaisesRegex(ValueError, workspace.batch_id(latest)):
                batch_view.find(self.archive)
            self.assertEqual(tc02_acceptance.history(self.archive)[0][1:], (latest, {}))
            self.assertEqual(batch_view.find(self.archive, workspace.batch_id(old))[0], old)
        current = self.layout.create("manual", self.epoch + 1)
        self.summary(current, self.epoch + 1)
        self.assertEqual(batch_view.find(self.archive)[0], current)

    def test_same_second_cross_midnight_and_discovery(self):
        old = self.archive / "reports/ucm-daily/batch.historical"
        old.mkdir(parents=True)
        self.summary(old, self.epoch-10)
        for kind in ("manual", "daily", "trial", "check", "build"):
            folder = self.layout.create(kind, self.epoch)
            self.summary(folder, self.epoch + (10 if kind == "daily" else 0 if kind == "manual" else 20))
            self.assertEqual(folder.parent.name, "2026-12-25")
            self.assertTrue(folder.name.startswith(kind + "-235959-"))
            if kind == "daily":
                current = folder
        later = self.layout.create("trial", self.epoch)
        self.assertNotEqual(folder, later)
        self.assertEqual(self.layout.create("trial", self.epoch+1).parent.name, "2026-12-26")
        self.assertEqual(batch_view.find(self.archive)[0], current)
        self.assertEqual(tc02_acceptance.history(self.archive)[0][1], current)
        self.assertEqual(batch_view.find(self.archive, old.name)[0], old)
        self.assertEqual(workspace.find(self.archive, workspace.batch_id(current)), current)
        with self.assertRaises(ValueError):
            workspace.find(old.parent, workspace.batch_id(current))
        conflict = old.parent / workspace.batch_id(current)
        conflict.mkdir()
        self.summary(conflict, self.epoch-5)
        with self.assertRaisesRegex(ValueError, "重复"):
            batch_view.find(self.archive)
        with self.assertRaisesRegex(ValueError, "重复"):
            workspace.find(self.archive, conflict.name)

    def test_audit_finds_unfinished_sessions_but_does_not_follow_links(self):
        old = self.archive / workspace.LEGACY
        legacy = workspace.ensure(old / "daily.abc12345")
        (legacy / "run-id").write_text("first")
        batch = self.layout.create("daily", self.epoch)
        current = workspace.prepare_case(batch, "TC-03")
        session = workspace.ensure(current / "work/daily.abc12345")
        (session / "run-id").write_text("second")
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "run-id").write_text("foreign")
        (current / "work/daily.outside1").symlink_to(outside, target_is_directory=True)
        items = list(audit.pending(self.archive))
        self.assertEqual({x["runId"] for x in items if "runId" in x}, {"first", "second"})
        self.assertEqual([x["batch"] for x in items if "batch" in x], [workspace.batch_id(batch)])
        self.summary(batch, self.epoch, notification={"state": "pending"})
        for path in (legacy, session):
            (path / "exit-code").write_text("0")
            (path / "daily-result.json").write_text("{}")
        self.assertEqual(list(audit.pending(self.archive)), [
            {"batch": workspace.batch_id(batch), "status": "notification-pending"}])

    def test_unsafe_boundaries_are_rejected(self):
        for bad in ("", "/", "/home/../work", "relative", "//server", "/x:/y", "/tmp/\n", "/x\\other"):
            with self.subTest(path=bad), self.assertRaises(ValueError):
                workspace.resolved({"UCM_DOCKER_WORK_ROOT": bad}, {"root": bad})
        for bad in ("", "..", "/x", "a/b", ".", "root:root", "a\n"):
            with self.assertRaises(ValueError):
                workspace.configured(dict(name=bad))
        outside = workspace.ensure(self.root / "outside")
        self.archive.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.layout.create("daily", self.epoch)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(list(workspace.folders(self.archive)), [])

    def test_only_root_owned_recent_dispatch_corrects_the_calendar(self):
        marker = self.root / "last-dispatch"
        marker.write_text("20261225\n")
        marker.chmod(0o600)
        start = datetime(2026, 12, 25, 11, tzinfo=workspace.BEIJING).timestamp()
        os.utime(marker, (start-2, start-2))
        host = dict(triggerUnit="kvclient-daily.timer", triggerTimeUs=int((start-1)*1e6))
        with patch.object(workspace, "MARKER", marker):
            self.assertEqual(workspace.scheduled_sample({}, start), start)
            self.assertEqual(workspace.scheduled_sample(host, start+3600), start+3600)
            if os.geteuid() == 0:
                self.assertEqual(workspace.scheduled_sample(host, start), start - 8*3600)
            marker.chmod(0o622)
            self.assertEqual(workspace.scheduled_sample(host, start), start)
            marker.write_text("not-a-day")
            marker.chmod(0o600)
            self.assertEqual(workspace.scheduled_sample(host, start), start)

    def test_fresh_nondefault_receipt_controls_folder_but_never_manual_runs(self):
        marker = self.root / "last-dispatch"
        at = datetime(2026, 12, 26, 13, tzinfo=workspace.BEIJING)
        start = at.timestamp() + 28796
        host = dict(triggerUnit="kvclient-daily.timer", triggerTimeUs=int((start-1)*1e6))
        for suffix, age in (("", 36000), ("-1300", 2), ("-2500", 2), ("-1259", 601)):
            p = marker.with_name(marker.name + suffix)
            p.write_text("20261226\n")
            p.chmod(0o600)
            os.utime(p, (start-age, start-age))
        with patch.object(workspace, "MARKER", marker):
            self.assertEqual(workspace.scheduled_sample({}, start), start)
            self.assertEqual(workspace.scheduled_sample(dict(host, triggerUnit="other.timer"), start), start)
            sample = workspace.scheduled_sample(host, start)
            if os.geteuid() == 0:
                self.assertEqual(sample, at.timestamp())
                self.assertTrue(self.layout.create("daily", sample).name.startswith("daily-130000-"))
            else:
                self.assertEqual(sample, start)
            os.utime(self.root / "last-dispatch-1259", (start-3, start-3))
            self.assertEqual(workspace.scheduled_sample(host, start), start)
            self.assertEqual(workspace.scheduled_sample(host, start+301), start+301)

    def test_actual_service_timeout_before_changing_a_timer(self):
        cfg = nightly.plans.load(ROOT / "config/trials/a5-assembly.json")
        for valid in ("infinity", "20h", "13h 1min", "1d 4h 15min 2s 9ms"):
            with patch.object(nightly_timer, "prop", return_value=valid):
                nightly_timer.check_budget(cfg)
        for invalid in ("", "?", "0s", "13h", "1min", "60", "12h garbage"):
            with self.subTest(invalid), patch.object(nightly_timer, "prop", return_value=invalid), \
                    self.assertRaises(ValueError):
                nightly_timer.check_budget(cfg)
        self.assertEqual(nightly_timer.timeout_seconds("5min 1.5s"), 301.5)

    def test_stable_legacy_and_host_card_locks(self):
        import fcntl
        old = workspace.ensure(self.archive / workspace.LEGACY)
        with (old / "nightly.lock").open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError), workspace.reserve(self.layout):
                self.fail("legacy controller still owns lock")
        with workspace.reserve(self.layout):
            with self.assertRaises(BlockingIOError), workspace.reserve(self.layout):
                self.fail("second launch")
        with patch.object(workspace, "HOST_LOCKS", self.root / "physical"):
            with workspace.host_cards([1, 2], old / "locks"):
                with self.assertRaises(ValueError), workspace.host_cards([2], self.root / "another"):
                    self.fail("card overlap")
                with workspace.host_cards([3], old / "locks"):
                    pass
            with workspace.host_cards([2], self.root / "another"):
                pass
