"""One-time Nightly activation of an existing timer, without a live service or NPU."""
import importlib.util
from datetime import datetime, timedelta
from pathlib import Path
import hashlib
import ssl
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("once", Path(__file__).parents[1] / "deploy/daily/nightly_once.py")
once = importlib.util.module_from_spec(spec)
spec.loader.exec_module(once)


class NightlyOnce(unittest.TestCase):
    def setUp(self):
        self.target = datetime(2026, 12, 24, 3, tzinfo=once.CHINA)
        self.now = (self.target - timedelta(hours=10)).timestamp()

    def test_host_eight_hours_fast_still_waits_ten_hours(self):
        for skew in (0, 8 * 3600 - 5):
            seconds = once.delay_seconds(self.target, self.now, self.now + skew)
            self.assertEqual(seconds, 36000)
            self.assertIn("OnCalendar=\nOnActiveSec=36000s", once.dropin(seconds))
            self.assertNotIn("*-*-*", once.dropin(seconds))

    def test_reject_wrong_day_past_and_overlong_wait(self):
        for day, skew in [(0, -5), (0, 14), (-1, 0), (1, 0)]:
            with self.subTest(day=day, skew=skew), self.assertRaises(ValueError):
                once.delay_seconds(self.target + timedelta(days=day), self.now, self.now + 3600 * skew)

    def test_only_independently_pinned_anchor(self):
        leaf = ssl.DER_cert_to_PEM_cert(b"leaf").encode()
        root = ssl.DER_cert_to_PEM_cert(b"trusted").encode()
        pin = hashlib.sha256(b"trusted").hexdigest()
        self.assertEqual(once.get_anchor(leaf + root, pin), root)
        with self.assertRaises(ValueError):
            once.get_anchor(leaf, pin)
        with self.assertRaises(ValueError):
            once.get_anchor(root, pin[:10])

    def test_refuse_to_change_active_timer_or_service(self):
        for states in (["active"], ["inactive", "enabled"], ["inactive", "disabled", "active"]):
            with patch.object(once, "prop", side_effect=states), self.assertRaises(ValueError):
                once.available()

    def test_one_shot_or_rollback_without_direct_service_start(self):
        for failure in ("", "calendar", "start", "state"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                file = Path(tmp) / "timer.d/90-nightly-once.conf"
                calls = []

                def ctl(*args):
                    calls.append(args)
                    if args == ("start", once.TIMER) and failure == "start":
                        raise subprocess.CalledProcessError(1, args)
                    return ""

                props = {"DropInPaths": str(file), "TimersCalendar": "old" if failure == "calendar" else "",
                         "Unit": once.SERVICE, "SubState": "dead" if failure == "state" else "waiting"}
                with patch.object(once, "OVERRIDE", file), patch.object(once, "available"), \
                        patch.object(once, "prop", side_effect=lambda u, k: props[k]), \
                        patch.object(once, "ctl", side_effect=ctl):
                    if failure:
                        with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                            once.arm(7200)
                        self.assertFalse(file.exists())
                    else:
                        once.arm(7200)
                        self.assertEqual(file.read_text(), once.dropin(7200))
                        self.assertIn(("start", once.TIMER), calls)
                    self.assertNotIn(("start", once.SERVICE), calls)
                    self.assertFalse(any(c[0] in ("enable", "restart") for c in calls))
