"""Offline contracts for site binding, the scheduler, transport and notification."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import nightly
import artifact_mirror as mirror
import notification_channels as channels
import scheduler_evidence as scheduler
import site_layout as layout


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()

    def test_default_units_stay_byte_identical(self):
        for name in layout.UNITS:
            self.assertEqual(layout.render(ROOT, layout.DEFAULT_SITE, name).replace(
                str(ROOT), str(layout.DEFAULT_ROOT)),
                (ROOT / "deploy" / "daily" / name).read_text(encoding="utf-8"))

    @unittest.skipUnless(os.name == "posix", "systemd uses POSIX paths")
    def test_custom_layout_keeps_only_host_paths_and_renders_consistently(self):
        root, site = self.base / "app", self.base / "config"
        folder = root / "deploy" / "daily"
        folder.mkdir(parents=True)
        for name in layout.UNITS:
            (folder / name).write_bytes((ROOT / "deploy" / "daily" / name).read_bytes())
        env = {"UCM_INSTALL_ROOT": str(root), "UCM_SITE_DIR": str(site), "SECRET": "unused"}
        with patch.object(layout, "DEFAULT_SITE", self.base / "unused"):
            self.assertEqual(layout.layout(root, env), site)
            layout.bind(root, site)
        self.assertNotIn("unused", layout.marker(root).read_text())
        self.assertEqual(layout.layout(root, {}), site)
        self.assertEqual(layout.site_dir(root), site)
        with self.assertRaises(ValueError):
            layout.layout(root, dict(env, UCM_SITE_DIR=str(self.base / "other")))
        text = layout.render(root, site, "kvclient-daily.service")
        self.assertIn("WorkingDirectory=" + str(root), text)
        self.assertIn("EnvironmentFile=" + str(site / "daily.env"), text)
        self.assertIn("nightly.py " + str(site / "nightly.json"), text)
        self.assertNotIn("/opt/inference-regression", text)
        self.assertNotIn("/etc/ucm-daily", text)
        self.assertIn(str(root), layout.render(root, site, "kvclient-master.service"))

    @unittest.skipUnless(os.name == "posix", "systemd uses POSIX paths")
    def test_layout_rejects_untrusted_paths(self):
        link = self.base / "redirect"
        link.symlink_to(self.base, target_is_directory=True)
        for name in ("/", "/etc", "relative", str(link / "site"), "/opt/app%u", "/opt/path name",
                     "/app/../etc", "/etc/dir\nExtra=1", "/opt/$VAR"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                layout.check_path(name)
        with self.assertRaises(ValueError):
            layout.layout(self.base, {"UCM_INSTALL_ROOT": str(self.base),
                                     "UCM_SITE_DIR": str(self.base / "config")})

    def test_mirror_never_allows_exceptions_writes_or_redirects(self):
        base = "https://store.example.org/artifacts"
        self.assertEqual(mirror.configured({mirror.KEY: base + "/"}), base)
        for address in ("http://mirror", base + "/../b", base + "?k=abc", "https://user@store",
                        base + "#hash", base + "\n", "https://x:99999", base + "/%2e"):
            with self.subTest(address=address), self.assertRaises(ValueError):
                mirror.configured({mirror.KEY: address})
        for flag in ("UCM_AUTO_BUILD", "UCM_RC_PUBLISH", "UCM_DAILY_INSECURE_DOWNLOADS"):
            with self.assertRaises(ValueError):
                mirror.configured({mirror.KEY: base, flag: "1"})
        self.assertIsNone(mirror.NoRedirect().redirect_request(None, None, 302, "", {}, "https://other"))
        with self.assertRaises(ValueError):
            mirror.read(base, options={"context": object()})
        with self.assertRaises(ValueError):
            mirror.base(base, "wheel", "../../../other")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Host receipts use flock")
    def test_local_outbox_is_idempotent_and_cannot_be_confirmed(self):
        folder = self.base / "batch.fixture"
        folder.mkdir()
        env = dict(UCM_NOTIFY_CHANNEL="outbox", UCM_NOTIFY_WHEN="always",
                   UCM_XIAOLUBAN_TOKEN="never", UCM_DSH_API_KEY="never")
        self.assertEqual(channels.environment(env), {channels.SWITCH: "outbox"})
        nightly.save(folder / "summary.json", dict(batch=folder.name, status="passed", phase="finished",
                     caseStatus="passed", cases={"TC-02": dict(status="passed", phase="passed", runId="sample")}))
        self.assertEqual(nightly.finish_delivery(folder, 0, env), 0)
        data = nightly.document(folder / "summary.json")
        self.assertEqual(data["notification"]["state"], "recorded")
        outbox = folder / "outbox.json"
        self.assertIn("TC-02 passed", outbox.read_text())
        self.assertNotIn("never", outbox.read_text())
        timestamp = outbox.stat().st_mtime_ns
        self.assertEqual(nightly.notify(folder, 0, env), "recorded")
        self.assertEqual(outbox.stat().st_mtime_ns, timestamp)
        data["notification"]["state"] = "confirmed"
        self.assertFalse(channels.receipt_matches(folder, data, {"state": "confirmed", "channel": "outbox"}))

    def test_off_skips_unknown_providers_and_no_secret_reaches_a_channel(self):
        env = dict(UCM_NOTIFY_WHEN="off", UCM_NOTIFY_CHANNEL="missing",
                   UCM_DSH_API_KEY="secret", GITHUB_TOKEN="secret", UCM_RC_TOKEN_FILE="secret")
        self.assertEqual(channels.issues(env, "daily.env"), [])
        self.assertEqual(nightly.notify(self.base, 2, env), "disabled")
        env["UCM_NOTIFY_WHEN"] = "always"
        self.assertTrue(channels.issues(env, "daily.env"))
        env["UCM_NOTIFY_CHANNEL"] = "xiaoluban"
        self.assertNotIn("secret", json.dumps(channels.environment(env)))

    def test_service_delivery_requires_real_exit_codes_and_expected_notification(self):
        report = dict(exitCode=0, serviceExitCode=0, finished=10, deliveryFinished=11)
        for policy, channel, state in (("off", "disabled", "disabled"), ("failure", "xiaoluban", "not-required"),
                                       ("always", "xiaoluban", "confirmed"), ("always", "outbox", "recorded")):
            report.update(notificationChannel=channel, notification=dict(policy=policy, state=state))
            self.assertTrue(scheduler.delivery_succeeded(report))
            for wrong in ("pending", "unknown", "recorded" if state != "recorded" else "confirmed"):
                self.assertFalse(scheduler.delivery_succeeded(dict(report, notification=dict(policy=policy, state=wrong))))
        for field in ("serviceExitCode", "exitCode"):
            for bad in (False, 0.0, None, 2):
                self.assertFalse(scheduler.delivery_succeeded(dict(report, **{field: bad})))
        self.assertFalse(scheduler.delivery_succeeded(dict(report, deliveryFinished=9)))

    def test_scheduler_requires_invocation_time_and_matching_journal(self):
        host = scheduler.service_context(dict(INVOCATION_ID="a"*32, TRIGGER_UNIT=scheduler.TIMER,
                                        TRIGGER_TIMER_REALTIME_USEC="2000000", UCM_DSH_API_KEY="secret"))
        self.assertNotIn("secret", json.dumps(host))
        item = {"host": host, "started": 2}
        self.assertFalse(scheduler.timer_matches(self.base, item, lambda *_: False))
        self.assertTrue(scheduler.timer_matches(self.base, item, lambda *_: True))
        for started, matches in ((301.999, True), (302, False), (86403, False)):
            item.update(started=started, selectionClock=dict(source="compensated", epoch=started - 28800))
            self.assertEqual(scheduler.timer_matches(self.base, item, lambda *_: True), matches)
        item["started"] = 1
        self.assertFalse(scheduler.timer_matches(self.base, item, lambda *_: True))
        self.assertNotIn("triggerUnit", scheduler.service_context({"TRIGGER_UNIT": scheduler.TIMER}))

    def test_direct_rc_call_cannot_bypass_automatic_exclusions(self):
        policy = {"weekday": 5, "wheel_required": ["TC-02"], "eligible_modes": ["dsh"]}
        base = dict(batch=self.base.name, mode="dsh", phase="rc-gate", started=1, enabledCases=["TC-02"])
        for changes in (dict(trial=True), dict(artifactProvider="mirror"), dict(exclusive=False),
                        dict(downloadTlsVerified=False), dict(mode="script"), dict(enabledCases=[])):
            with self.subTest(changes=changes), patch.object(nightly.promotion, "publish") as publish:
                args = (self.base, dict(base, **changes), {"UCM_RC_PUBLISH": "1"}, policy)
                self.assertEqual(nightly.promotion.decide(*args)["status"], "not-applicable")
                self.assertEqual(nightly.promotion.evaluate(*args)["status"], "blocked")
                publish.assert_not_called()
