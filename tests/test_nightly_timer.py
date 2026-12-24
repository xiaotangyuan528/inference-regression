"""Run the operator's schedule transition against isolated files and a fake unit manager."""
from contextlib import ExitStack
from email.utils import formatdate
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import nightly_timer as timer

ONCE = (b"# kvclient nightly-once\n[Timer]\nOnCalendar=\nOnActiveSec=35001s\n"
        b"RandomizedDelaySec=0\nAccuracySec=1s\nPersistent=false\nRemainAfterElapse=no\n")


class NightlyTimer(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        base = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.site, self.root = base / "site", base / "framework"
        self.units, self.once = base / "units", base / "run" / "90-nightly-once.conf"
        self.templates = self.root / "deploy/daily"
        for folder in (self.site, self.templates, self.units, self.once.parent, self.root / ".daily-deps"):
            folder.mkdir(parents=True)
        for name in (timer.TIMER, timer.SERVICE, "kvclient-nightly.timer"):
            shutil.copyfile(ROOT / "deploy/daily" / name, self.templates / name)
        self.file = self.units / timer.TIMER
        self.marker = timer.site_layout.marker(self.root)
        self.marker.write_text(json.dumps(dict(root=str(self.root), site=str(self.site))))
        for name in (timer.SERVICE, timer.TIMER):
            (self.units / name).write_bytes(timer.site_layout.render(self.root, self.site, name).encode())
        self.original = self.file.read_bytes(), self.marker.read_bytes()
        self.props = dict(ActiveState="inactive", UnitFileState="disabled", SubState="dead",
                          NextElapseUSecRealtime="tomorrow", Unit=timer.SERVICE, TimersCalendar="03:00")
        self.calls = []
        self.overrides = None
        self.service = "inactive"
        stack.enter_context(patch.multiple(timer, SYSTEM=self.units, ONCE=self.once, prop=self.prop, ctl=self.ctl))

    def prop(self, key, unit=timer.TIMER):
        if key == "FragmentPath":
            return str(self.units / unit)
        if key == "DropInPaths":
            if unit == timer.SERVICE:
                return ""
            return self.overrides or (str(self.once) if self.once.exists() else "")
        return self.service if unit == timer.SERVICE else self.props[key]

    def ctl(self, action, *args):
        self.calls.append((action, *args))
        self.assertIn(action, {"enable", "disable", "start", "stop", "daemon-reload"})
        if action != "daemon-reload":
            self.assertEqual(args, (timer.TIMER,))
        if action in ("enable", "disable"):
            self.props["UnitFileState"] = action + "d"
        if action == "start":
            self.props.update(ActiveState="active", SubState="waiting")
        if action == "stop":
            self.props.update(ActiveState="inactive", SubState="dead")

    def apply(self, enable=True):
        return timer.configure(self.root, self.site, enable=enable)

    def unchanged(self):
        self.assertEqual(self.original, (self.file.read_bytes(), self.marker.read_bytes()))

    def test_expired_once_and_old_calendar_migrate_once(self):
        self.once.write_bytes(ONCE)
        self.apply(False)
        self.unchanged()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.once.read_bytes(), ONCE)
        self.apply()
        self.assertFalse(self.once.exists())
        self.assertEqual(self.file.read_bytes(), (self.templates / "kvclient-nightly.timer").read_bytes())
        self.assertEqual(json.loads(self.marker.read_bytes())["schedule"], "nightly")
        backup, = self.site.glob(".before-timer-*")
        self.assertEqual((backup / self.once.name).read_bytes(), ONCE)
        self.assertEqual((backup / timer.TIMER).read_bytes(), self.original[0])
        self.apply()
        self.assertEqual(self.calls, [("daemon-reload",), ("enable", timer.TIMER), ("start", timer.TIMER)])

    def test_default_site_without_marker_can_migrate(self):
        self.marker.unlink()
        with patch.object(timer.site_layout, "DEFAULT_SITE", self.site):
            for name in (timer.SERVICE, timer.TIMER):
                (self.units / name).write_bytes(timer.site_layout.render(self.root, self.site, name).encode())
            self.apply()
            self.assertEqual(timer.site_layout.site_dir(self.root), self.site)
            self.assertIn("03:00:00 Asia/Shanghai", self.file.read_text())

    def test_active_unknown_custom_or_live_units_are_preserved(self):
        self.service = "activating"
        with self.assertRaises(ValueError):
            self.apply()
        self.service = "inactive"
        self.once.write_bytes(ONCE)
        self.props["ActiveState"] = "active"
        with self.assertRaises(ValueError):
            self.apply()
        self.props["ActiveState"] = "inactive"
        self.overrides = "custom.conf"
        with self.assertRaises(ValueError):
            self.apply()
        self.overrides = None
        self.once.write_bytes(ONCE + b"X=1\n")
        with self.assertRaises(ValueError):
            self.apply()
        self.assertEqual(self.once.read_bytes(), ONCE + b"X=1\n")
        self.unchanged()
        self.assertEqual(self.calls, [])

    def test_failed_activation_restores_previous_files_and_state(self):
        self.once.write_bytes(ONCE)
        self.props["NextElapseUSecRealtime"] = ""
        with self.assertRaises(ValueError):
            self.apply()
        self.unchanged()
        self.assertEqual(self.once.read_bytes(), ONCE)
        self.assertEqual(self.props["ActiveState"], "inactive")
        self.assertEqual(self.props["UnitFileState"], "disabled")
        self.assertEqual(self.calls[-1], ("daemon-reload",))

    def test_bad_time_or_redirect_fails_before_any_unit_change(self):
        response = MagicMock(status=200, headers={"Date": formatdate(1700000000, usegmt=True)})

        def open_request(request, **kwargs):
            self.assertTrue(kwargs["context"].check_hostname)
            response.url = request.full_url
            return MagicMock(__enter__=lambda self: response)

        with (patch.object(timer, "urlopen", side_effect=open_request),
              patch.object(timer.time, "time", return_value=1700000001) as now):
            timer.clock_check()
            for seconds in (28800, -28800):
                now.return_value = 1700000000 + seconds
                with self.assertRaisesRegex(ValueError, "28800"):
                    timer.clock_check()
            now.return_value = 1700000000
            response.status = 302
            with self.assertRaisesRegex(ValueError, "可信 HTTPS"):
                timer.clock_check()
        self.unchanged()
        self.assertFalse(self.calls)
