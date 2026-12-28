"""Clock-only scheduling for installed and prospective sites. Never contact systemd or the network."""
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timedelta
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy/daily"))
sys.path.insert(0, str(ROOT / "scripts/daily"))
import beijing_schedule as clock
import nightly_timer as timer

NOW = datetime(2026, 12, 24, 17, 6, tzinfo=clock.BEIJING)
DUE = datetime(2026, 12, 25, 3, tzinfo=clock.BEIJING)
DAY = "20261225"


class BeijingClock(unittest.TestCase):
    def test_projection_and_cross_year(self):
        self.assertEqual(clock.route(NOW, 0), ("native", DUE))
        self.assertEqual(clock.route(NOW, 28796), ("compensated", DUE))
        self.assertEqual(clock.check_day(DUE, 28796).isoformat(), "2026-12-25T10:59:56+08:00")
        self.assertEqual(clock.route(NOW, -3600), ("compensated", DUE))
        self.assertEqual(clock.check_day(DUE, -3600).hour, 2)
        self.assertEqual(clock.target(DUE.replace(day=31)), DUE.replace(year=2027, month=1, day=1))
        for offset in (-86400, -10800, -10790, 75600, 86400):
            with self.assertRaisesRegex(ValueError, "取包日"):
                clock.check_day(DUE, offset)

    def test_native_tolerance_and_midnight(self):
        self.assertEqual(clock.route(NOW, 120)[0], "native")
        self.assertEqual(clock.route(NOW, -121)[0], "compensated")
        # The host has already passed its own 03:00, though Beijing is still at 02:59.
        self.assertEqual(clock.route(DUE - timedelta(minutes=1), 90)[1],
                         DUE + timedelta(days=1, seconds=-90))
        self.assertEqual(clock.target(DUE - timedelta(hours=3)), DUE)

    def test_never_backfill_or_duplicate(self):
        self.assertEqual(clock.target(DUE), DUE + timedelta(days=1))
        self.assertEqual(clock.target(DUE, running=True), DUE)
        self.assertEqual(clock.target(DUE + timedelta(seconds=299), running=True), DUE)
        self.assertEqual(clock.target(DUE + timedelta(seconds=300), running=True), DUE + timedelta(days=1))
        self.assertEqual(clock.target(DUE, DAY, running=True), DUE + timedelta(days=1))
        with self.assertRaisesRegex(ValueError, "晚于"):
            clock.target(DUE, "20261226", running=True)

    def test_verified_fresh_clock_only(self):
        headers = {"Date": "Thu, 24 Dec 2026 09:06:00 GMT"}
        response = Mock(status=200, headers=headers)
        def request(req, **kwargs):
            self.assertTrue(kwargs["context"].check_hostname)
            self.assertEqual(req.get_header("Cache-control"), "no-cache")
            response.url = req.full_url if not redirect else "https://other.invalid/"
            ctx = Mock()
            ctx.__enter__ = Mock(return_value=response)
            ctx.__exit__ = Mock(return_value=False)
            return ctx
        redirect = False
        with patch.object(clock, "urlopen", request), patch.object(clock.time, "monotonic", return_value=7):
            self.assertEqual(clock.reference(), NOW)
            for key, value in (("Age", "5"), ("Date", "invalid"), ("Date", "Thu, 24 Dec 2026 09:06:00")):
                with patch.dict(headers, {key: value}), self.assertRaisesRegex(ValueError, "可信校时"):
                    clock.reference()
            redirect = True
            with self.assertRaisesRegex(ValueError, "可信校时"):
                clock.reference()
        with patch.object(clock, "urlopen", side_effect=OSError("private")), self.assertRaisesRegex(ValueError, "可信校时"):
            clock.reference()


class Host(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        if os.name == "nt":
            stack.enter_context(patch.dict(sys.modules, {"fcntl": Mock(LOCK_EX=2, LOCK_NB=4)}))
        self.temp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.root, self.site = self.temp / "root", self.temp / "site"
        self.site.mkdir()
        self.env = self.site / "daily.env"
        self.output = stack.enter_context(redirect_stdout(io.StringIO()))
        self.calls = []
        self.states = {}
        for name in (clock.TIMER, clock.SERVICE, clock.HELPER):
            self.states[name] = dict(ActiveState="inactive", UnitFileState="disabled", DropInPaths="",
                                     TimersCalendar="", TimersMonotonic="OnActiveUSec=1s",
                                     Unit=clock.SERVICE, LoadState="loaded", StatusText="ready")
        for name in ("kvclient-2min-test.service", "kvclient-2min-test.timer"):
            self.states[name] = dict(LoadState="not-found", ActiveState="inactive", SubState="dead")
        self.state = self.temp / "state"
        self.helper = self.temp / clock.HELPER
        self.states[clock.HELPER]["FragmentPath"] = str(self.helper)
        self.once = self.temp / "run" / "90-nightly-once.conf"
        self.extra = self.once.with_name("99-kvclient-beijing.conf")
        self.api = Mock(ONCE=self.once, replace=timer.replace, regular=timer.regular)
        stack.enter_context(patch.multiple(clock, UNIT=self.helper, STATE=self.state, SLOT="03:00",
            PROGRAM=self.state / "beijing_schedule.py", LAST=self.state / "last-dispatch",
            FIRST=self.state / "first-day", EXTRA=self.extra, ROOT=self.root, SITE=self.site,
            verify_site=Mock(return_value=self.api), ctl=self.command, prop=self.prop,
            reference=Mock(return_value=NOW)))
        stack.enter_context(patch.object(clock.time, "time", return_value=NOW.timestamp() + 28796))
        stack.enter_context(patch.object(clock.os, "geteuid", return_value=0, create=True))
        stack.enter_context(patch.object(clock, "secure"))
        stack.enter_context(patch.object(clock, "site_path", return_value=self.site))
        self.ctl_error = False

    def prop(self, unit, key):
        if unit == clock.TIMER and key == "DropInPaths":
            return " ".join(str(path) for path in (self.once, self.extra) if path.exists())
        return self.states[unit][key]

    def command(self, *args):
        self.calls.append(args)
        if args[0] == "enable":
            if self.ctl_error:
                raise ValueError("cannot register")
            self.states[clock.HELPER].update(ActiveState="active", UnitFileState="enabled")
        elif args[0] == "disable":
            self.states[clock.HELPER].update(ActiveState="inactive", UnitFileState="disabled")
        elif args[0] == "start":
            self.assertEqual(args, ("start", clock.TIMER))
            self.assertEqual(self.extra.read_bytes(), clock.ONCE)
            self.assertEqual(clock.last_day(), clock.reference.return_value.strftime("%Y%m%d"))
            self.states[clock.TIMER]["ActiveState"] = "active"
        else:
            self.assertEqual(args, ("daemon-reload",))
        return ""

    def switch_a5(self, previous, requested, now, expected, *, bad_status=False):
        self.env.write_text("")
        (self.site / "nightly.json").write_text('{"environment":"a5"}')
        self.state.mkdir()
        old_unit = clock.unit_text(self.root, self.site, previous)
        self.helper.write_bytes(old_unit)
        code = Path(clock.__file__).read_bytes()
        setting = f'A5_TIME = "{clock.A5_TIME}"'.encode()
        self.assertEqual(code.count(setting), 1)
        old_code = code.replace(setting, f'A5_TIME = "{previous}"'.encode())
        clock.PROGRAM.write_bytes(old_code)
        release = self.temp / "release.py"
        release.write_bytes(code.replace(setting, f'A5_TIME = "{requested}"'.encode()))
        (self.state / "last-dispatch").write_text(DAY)
        if previous != "03:00":
            (self.state / ("last-dispatch-" + previous.replace(":", ""))).write_text(DAY)
        clock.FIRST.write_text(DAY)
        clock.reference.return_value = now
        clock.time.time.return_value = now.timestamp() + 28796
        self.states[clock.HELPER].update(ActiveState="active", UnitFileState="enabled")

        def control(*args):
            if args == ("stop", clock.HELPER):
                self.states[clock.HELPER].update(ActiveState="inactive")
            elif args == ("start", clock.HELPER):
                status = "unexpected" if bad_status else f"Beijing {requested} target {expected.isoformat()}"
                self.states[clock.HELPER].update(ActiveState="active", StatusText=status)
            else:
                self.assertEqual(args, ("daemon-reload",))
            return ""

        with patch.multiple(clock, __file__=str(release), A5_TIME=requested, ctl=control):
            if bad_status:
                with self.assertRaisesRegex(ValueError, "预期排期"):
                    clock.main(["apply-a5", "--site-env"])
            else:
                clock.main(["apply-a5", "--site-env"])
        backup, = self.state.glob("before-slot-*")
        self.assertEqual((backup / self.helper.name).read_bytes(), old_unit)
        self.assertEqual((backup / clock.PROGRAM.name).read_bytes(), old_code)
        self.assertTrue(clock.helper_enabled())
        self.assertEqual((self.state / "last-dispatch").read_text(), DAY)
        if previous != "03:00":
            self.assertEqual((self.state / ("last-dispatch-" + previous.replace(":", ""))).read_text(), DAY)
        if bad_status:
            self.assertEqual(clock.PROGRAM.read_bytes(), old_code)
            self.assertEqual(self.helper.read_bytes(), old_unit)
            return
        self.assertEqual(clock.PROGRAM.read_bytes(), release.read_bytes())
        self.assertEqual(self.helper.read_bytes(), clock.unit_text(self.root, self.site, requested))
        self.assertEqual(clock.route(now, 28796, clock.last_day(), running=True)[1], expected)

    def test_switch_to_0940_retains_previous_receipt_and_skips_missed_window(self):
        at = DUE.replace(hour=9, minute=40)
        self.switch_a5("03:00", "09:40", at - timedelta(seconds=96), at)
        self.assertEqual(clock.LAST, self.state / "last-dispatch-0940")
        self.assertEqual(clock.check_day(at, 28794).strftime("%H:%M:%S"), "17:39:54")
        self.assertEqual(clock.target(at + timedelta(minutes=4, seconds=59), running=True), at)
        self.assertEqual(clock.target(at + timedelta(minutes=5), running=True), at + timedelta(days=1))
        self.assertEqual(clock.target(at, DAY, running=True), at + timedelta(days=1))

    def test_afternoon_acceptance_is_independent_of_morning_receipt(self):
        at = DUE.replace(hour=13, minute=0)
        self.switch_a5("03:00", "13:00", at - timedelta(minutes=42), at)
        self.assertEqual(clock.LAST, self.state / "last-dispatch-1300")
        self.assertEqual(clock.check_day(at, 28796).strftime("%H:%M:%S"), "20:59:56")
        clock.LAST.write_text(DAY)
        self.assertEqual(clock.target(at, clock.last_day(), running=True), at + timedelta(days=1))

    def test_afternoon_acceptance_restores_next_morning_without_backfill(self):
        self.switch_a5("13:00", "03:00", DUE.replace(hour=14), DUE + timedelta(days=1))
        self.assertEqual(clock.LAST, self.state / "last-dispatch")
        self.assertFalse(self.calls)

    def test_installed_a5_keeps_morning_receipt_and_dispatches_new_slot_only_once(self):
        at = DUE.replace(hour=11, minute=10)
        self.switch_a5("03:00", "11:10", at - timedelta(minutes=8), at)
        self.assertEqual(clock.last_day(), "")
        clock.reference.return_value = at
        clock.time.time.return_value = at.timestamp() + 28796
        clock.dispatch(self.api, self.root, self.site, DAY)
        self.assertEqual(clock.target(at, clock.last_day(), running=True), at + timedelta(days=1))
        self.assertEqual(self.calls.count(("start", clock.TIMER)), 1)

    def test_return_to_0300_keeps_both_receipts_and_waits_until_tomorrow(self):
        tomorrow = DUE + timedelta(days=1)
        self.switch_a5("11:10", "03:00", DUE.replace(hour=11, minute=45), tomorrow)
        self.assertEqual(clock.LAST, self.state / "last-dispatch")
        self.assertEqual(clock.check_day(tomorrow, 28796).isoformat(), "2026-12-26T10:59:56+08:00")
        self.assertFalse(self.calls)

    def test_return_to_0300_rolls_back_on_unexpected_service_status(self):
        self.switch_a5("11:10", "03:00", DUE.replace(hour=12), DUE + timedelta(days=1), bad_status=True)

    def test_preinstall_plan_does_not_touch_system(self):
        self.assertEqual(clock.main([]), 0)
        self.assertIn("PREINSTALL=ready", self.output.getvalue())
        self.assertIn("PLAN=compensated BUSINESS_DATE=" + DAY, self.output.getvalue())
        clock.verify_site.assert_not_called()
        self.assertFalse(self.helper.exists())
        self.assertFalse(self.calls)

    def test_preinstall_reports_a_loaded_countdown_without_enabling(self):
        self.states[clock.TIMER]["TimersMonotonic"] = "OnActiveUSec=2min"
        with patch.object(Path, "is_dir", return_value=True):
            self.assertEqual(clock.main([]), 0)
        self.assertIn("OnActiveUSec=2min", self.output.getvalue())
        self.assertIn("快约 07:59:56", self.output.getvalue())
        self.assertFalse(self.calls)

    def test_pending_two_minute_trial_is_never_interrupted(self):
        for name in ("kvclient-2min-test.timer", "kvclient-2min-test.service"):
            with patch.dict(self.states[name], LoadState="loaded", ActiveState="activating"):
                with self.assertRaisesRegex(ValueError, "临时试跑"):
                    clock.enable(self.root, self.site, "compensated")
                with self.assertRaisesRegex(ValueError, "临时试跑"):
                    clock.dispatch(self.api, self.root, self.site, DAY)
        self.assertFalse(self.calls)
        self.assertFalse(self.extra.exists())

    def test_completed_temporary_timer_is_harmless(self):
        self.states["kvclient-2min-test.timer"].update(LoadState="loaded", ActiveState="active", SubState="elapsed")
        clock.check_trial()
        self.assertFalse(self.calls)

    def test_residual_calendar_or_missing_countdown_must_not_dispatch(self):
        clock.enable(self.root, self.site, "compensated")
        clock.reference.return_value = DUE
        clock.time.time.return_value = DUE.timestamp() + 28796
        for key, value in (("TimersCalendar", "01:00"), ("TimersMonotonic", "")):
            with patch.dict(self.states[clock.TIMER], {key: value}), self.assertRaisesRegex(ValueError, "核对本轮"):
                clock.dispatch(self.api, self.root, self.site, DAY)
            self.assertFalse(self.extra.exists())
            self.assertFalse(clock.LAST.exists())
        self.assertNotIn(("start", clock.TIMER), self.calls)

    def test_native_delegates_unchanged(self):
        clock.enable(self.root, self.site, "native")
        self.api.main.assert_called_once_with(["enable-nightly"])
        self.assertFalse(self.helper.exists())
        self.assertEqual(self.calls, [])

    def test_enabled_site_and_repeat_and_disable(self):
        self.env.write_text("UCM_NOTIFY_WHEN=off\n")
        self.env.chmod(0o600)
        old = self.env.read_bytes()
        self.assertEqual(clock.main(["plan", "--site-env"]), 0)
        self.assertFalse(self.calls)
        self.assertEqual(clock.main(["enable", "--site-env"]), 0)
        self.assertEqual(clock.FIRST.read_text().strip(), DAY)
        self.assertEqual(clock.route(NOW, 0, running=True), ("compensated", DUE))
        self.assertTrue(clock.helper_enabled())
        self.assertEqual(clock.main(["enable", "--site-env"]), 0)
        self.assertEqual(self.calls.count(("enable", "--now", clock.HELPER)), 1)
        self.assertEqual(clock.main(["disable"]), 0)
        self.assertFalse(clock.helper_enabled())
        self.assertFalse(self.extra.exists())
        self.assertEqual(old, self.env.read_bytes())
        self.assertFalse(any(entry[-1] in (clock.TIMER, clock.SERVICE) for entry in self.calls))

    def test_busy_or_conflict_are_preserved(self):
        for unit, field, value in [(clock.SERVICE, "ActiveState", "activating"),
                                   (clock.TIMER, "ActiveState", "active"),
                                   (clock.TIMER, "UnitFileState", "enabled")]:
            with patch.dict(self.states[unit], {field: value}), self.assertRaises(ValueError):
                clock.enable(self.root, self.site, "compensated")
        self.assertFalse(self.calls)
        self.helper.write_bytes(b"third party")
        with self.assertRaises(ValueError):
            clock.enable(self.root, self.site, "compensated")
        self.assertEqual(self.helper.read_bytes(), b"third party")

    def test_setup_failure_rolls_back(self):
        self.ctl_error = True
        with self.assertRaisesRegex(ValueError, "cannot register"):
            clock.enable(self.root, self.site, "compensated")
        self.assertFalse(self.helper.exists())
        self.assertFalse(clock.PROGRAM.exists())
        self.assertFalse(clock.helper_enabled())

    def test_daily_dispatch_after_host_correction_and_after_restart(self):
        clock.enable(self.root, self.site, "compensated")
        self.once.parent.mkdir()
        self.once.write_bytes(b"preserve installed 120s override")
        for date, offset in ((DUE, 28796), (DUE + timedelta(days=1), 0)):
            day = date.strftime("%Y%m%d")
            clock.reference.return_value = date
            clock.time.time.return_value = date.timestamp() + offset
            clock.dispatch(self.api, self.root, self.site, day)
            self.assertTrue(self.extra.exists())
            self.states[clock.TIMER]["ActiveState"] = "inactive"
            clock.cleanup()
            self.assertFalse(self.extra.exists())
            self.assertEqual(self.once.read_bytes(), b"preserve installed 120s override")
            with self.assertRaisesRegex(ValueError, "已经触发"):
                clock.dispatch(self.api, self.root, self.site, day)
            self.assertFalse(self.extra.exists())
        self.assertEqual(self.calls.count(("start", clock.TIMER)), 2)

    def test_failed_recheck_or_wrong_day_does_not_dispatch(self):
        clock.enable(self.root, self.site, "compensated")
        clock.reference.side_effect = ValueError("TLS")
        with self.assertRaisesRegex(ValueError, "TLS"):
            clock.dispatch(self.api, self.root, self.site, DAY)
        clock.reference.side_effect = None
        clock.reference.return_value = DUE
        clock.time.time.return_value = DUE.timestamp() + 86400
        with self.assertRaisesRegex(ValueError, "取包日"):
            clock.dispatch(self.api, self.root, self.site, DAY)
        self.assertFalse(self.extra.exists())
        self.assertFalse(clock.LAST.exists())
        self.assertNotIn(("start", clock.TIMER), self.calls)

    def test_new_service_never_launches_immediately_in_grace_period(self):
        self.env.touch()
        now = DUE + timedelta(minutes=1)
        clock.reference.return_value = now
        clock.time.time.return_value = now.timestamp() + 28800
        clock.enable(self.root, self.site, "compensated")
        with patch.object(clock, "notify") as ready, patch.object(clock.time, "sleep", side_effect=KeyboardInterrupt) as sleep:
            with self.assertRaises(KeyboardInterrupt):
                clock.serve(self.root, self.site)
        ready.assert_called_once_with(DUE + timedelta(days=1))
        sleep.assert_called_once_with(3600)
        self.assertNotIn(("start", clock.TIMER), self.calls)

    def test_original_timer_fires_once_then_waits_for_next_day(self):
        self.env.touch()
        clock.enable(self.root, self.site, "compensated")
        clock.reference.return_value = DUE - timedelta(seconds=15)
        clock.time.time.return_value = clock.reference.return_value.timestamp() + 28796
        def advance(seconds):
            if seconds == 15:
                clock.reference.return_value = DUE
                clock.time.time.return_value = DUE.timestamp() + 28796
            elif seconds == 60:
                self.states[clock.TIMER]["ActiveState"] = "inactive"
            else:
                raise KeyboardInterrupt()
        with patch.object(clock, "notify") as ready, patch.object(clock.time, "sleep", side_effect=advance):
            with self.assertRaises(KeyboardInterrupt):
                clock.serve(self.root, self.site)
        ready.assert_called_with(DUE + timedelta(days=1))
        self.assertEqual(self.calls.count(("start", clock.TIMER)), 1)
        self.assertEqual(clock.last_day(), DAY)
        self.assertFalse(self.extra.exists())


if __name__ == "__main__":
    unittest.main()
