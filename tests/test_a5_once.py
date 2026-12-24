"""Rehearse the temporary A5 timer without starting systemd or occupying cards."""
import importlib.util
from email.utils import formatdate
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import test_nightly_timer as fixture

spec = importlib.util.spec_from_file_location("trial_once", ROOT / "deploy/daily/nightly_once.py")
once = importlib.util.module_from_spec(spec)
spec.loader.exec_module(once)


class Trial(unittest.TestCase):
    def setUp(self):
        base = self.base = fixture.NightlyTimer()
        base.setUp()
        self.addCleanup(base.doCleanups)
        base.once.write_bytes(fixture.ONCE)
        base.service = "failed"
        self.target = once.datetime(2026, 12, 25, 3, tzinfo=once.CHINA)
        self.now = self.target.timestamp() - 51000
        self.local = self.now + 28796
        self.failure = ""
        for mock in (patch.object(once, "ROOT", base.root), patch.object(once, "reference", return_value=self.now),
                     patch.object(once.time, "time", return_value=self.local),
                     patch.object(once.timer, "ctl", side_effect=self.control)):
            mock.start()
            self.addCleanup(mock.stop)

    def control(self, action, *args):
        base = self.base
        if action == "list-timers":
            return "fixture"
        if action == "daemon-reload" and self.failure != "reload":
            base.props["TimersCalendar"] = "" if base.once.exists() else "01:00"
        if action == "start" and self.failure == "start":
            raise subprocess.CalledProcessError(1, args)
        result = base.ctl(action, *args)
        if action == "start" and self.failure == "state":
            base.props["SubState"] = "dead"
        return result

    def schedule(self, arm=True):
        once.schedule(self.base.site, self.target, arm)

    def test_site_fast_and_correct_are_same_day(self):
        for delta in (28796, 0):
            sec, shown = once.delay(self.target, self.now, self.now + delta)
            self.assertEqual(sec, 51000)
            self.assertEqual(shown, self.target + once.timedelta(seconds=delta))

    def test_reject_past_too_far_and_wrong_day(self):
        for wait, skew in [(0, 0), (30, 0), (86401, 0), (100, -14400), (100, 50000)]:
            ref = self.target.timestamp() - wait
            with self.assertRaises(ValueError):
                once.delay(self.target, ref, ref + skew)

    def test_check_is_read_only_and_real_run_replaces_stale_delay_once(self):
        b = self.base
        self.schedule(False)
        self.assertFalse(b.calls)
        self.assertEqual(b.once.read_bytes(), fixture.ONCE)
        self.schedule()
        self.assertEqual(b.once.read_bytes(), fixture.ONCE.replace(b"35001s", b"51000s"))
        backup, = b.site.glob(".before-once-*")
        self.assertEqual((backup / b.once.name).read_bytes(), fixture.ONCE)
        self.assertEqual(b.calls, [("daemon-reload",), ("start", once.TIMER)])
        with self.assertRaises(ValueError):
            self.schedule()
        self.assertEqual(b.props["UnitFileState"], "disabled")
        b.unchanged()

    def test_accept_no_old_countdown(self):
        self.base.once.unlink()
        self.schedule()
        self.assertEqual(self.base.props["SubState"], "waiting")
        self.base.unchanged()

    def test_reject_other_units_or_active_jobs(self):
        b = self.base
        b.service = "activating"
        with self.assertRaises(ValueError):
            self.schedule()
        b.service = "failed"
        b.props["UnitFileState"] = "enabled"
        with self.assertRaises(ValueError):
            self.schedule()
        b.props["UnitFileState"] = "disabled"
        b.once.write_bytes(fixture.ONCE + b"X=1\n")
        with self.assertRaises(ValueError):
            self.schedule()
        self.assertFalse(b.calls)
        self.assertEqual(b.once.read_bytes(), fixture.ONCE + b"X=1\n")

    def test_rollback_works_before_or_after_start(self):
        b = self.base
        for self.failure in ("reload", "start", "state"):
            with self.assertRaises((subprocess.CalledProcessError, ValueError)):
                self.schedule()
            self.assertEqual(b.once.read_bytes(), fixture.ONCE)
            self.assertEqual(b.props["ActiveState"], "inactive")
            self.assertEqual(b.props["UnitFileState"], "disabled")
            b.unchanged()

    def test_previous_override_can_be_retired_by_permanent_timer(self):
        b = self.base
        self.schedule()
        b.props.update(ActiveState="inactive", SubState="dead")
        b.apply()
        self.assertFalse(b.once.exists())
        self.assertEqual(b.props["UnitFileState"], "enabled")
        self.assertIn("03:00:00 Asia/Shanghai", b.file.read_text())


class TimeSource(unittest.TestCase):
    def test_check_url_status_tls_and_freshness(self):
        def open_request(req, **kwargs):
            self.assertTrue(kwargs["context"].check_hostname)
            response.url = req.full_url + suffix
            return MagicMock(__enter__=lambda _: response)

        for status, suffix, age in ((200, "", "0"), (200, "x", "0"), (503, "", "0"), (200, "", "2")):
            response = MagicMock(status=status, headers={"Date": formatdate(1700000000, usegmt=True), "Age": age})
            with patch.object(once, "urlopen", side_effect=open_request):
                if status == 200 and not suffix and age == "0":
                    self.assertEqual(once.reference(), 1700000000)
                else:
                    with self.assertRaises(ValueError):
                        once.reference()
