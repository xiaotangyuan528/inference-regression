"""Install and scheduled replay share a trusted Wheel without granting release permission."""
from contextlib import redirect_stdout
import io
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
import run_options
import tc02_site
import wheel_catalog


class InstalledReplay(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "nightly.json"
        self.target = self.root / "daily.env"
        self.candidate = json.loads((ROOT / "config/trial-candidates.json").read_bytes())["wheel"]
        self.env = {"UCM_INSTALL_ENVIRONMENT": "a5", "UCM_INSTALL_MODE": "script",
                    "UCM_INSTALL_UNATTENDED": "1", "UCM_INSTALL_NOTIFY": "off", "UCM_INSTALL_PIN_WHEEL": "1",
                    "UCM_SHARED_HBM_RESERVE_GIB": "8"}
        self.pin = {"UCM_DAILY_REPLAY_WHEEL": self.candidate["version"],
                    "UCM_DAILY_WHEEL_MANIFEST_SHA256": self.candidate["manifest_sha256"]}
        with patch.dict(os.environ, self.env, clear=True):
            site = tc02_site.site_template()
            site["images"]["minimax"] = "sha256:" + "1"*64
            self.path.write_text(json.dumps(site))
        self.target.write_bytes(tc02_site.TEMPLATE.read_bytes())
        self.target.chmod(0o600)

    def test_local_install_profile_and_noninteractive_pin(self):
        out = io.StringIO()
        with patch.dict(os.environ, self.env, clear=True), redirect_stdout(out):
            tc02_site.install_defaults(self.path)
            self.assertEqual(out.getvalue().splitlines(), [
                "quay.io/ascend/vllm-ascend:v0.30.0-a5", "/home/kvclient-daily", "8"])
            with patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
                tc02_site.configure(self.target)
                first = self.target.read_bytes()
                tc02_site.configure(self.target)
        self.assertEqual(first, self.target.read_bytes())
        for k, v in dict(self.pin, UCM_NOTIFY_WHEN="off", UCM_SHARED_HBM_RESERVE_GIB="8").items():
            self.assertIn(f"{k}='{v}'", first.decode().splitlines())
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)

    def test_kit_version_selection_and_explicit_return_to_latest_preserve_site(self):
        env = dict(self.env, UCM_INSTALL_PIN_WHEEL="0.1.0rc16",
                   UCM_INSTALL_PUBLIC_PINS=json.dumps({"wheel": self.candidate["manifest_sha256"]}))
        with patch.dict(os.environ, env, clear=True):
            tc02_site.configure(self.target)
        text = self.target.read_text()
        self.assertIn("UCM_DAILY_REPLAY_WHEEL='0.1.0rc16'", text)
        self.assertIn(wheel_catalog.pin("0.1.0rc16"), text)
        self.assertNotIn(self.candidate["manifest_sha256"], text)
        self.assertIn("UCM_DAILY_INSECURE_DOWNLOADS='1'", text)
        self.target.write_text(text + "https_proxy='http://example.invalid:8080'\nGIT_SSL_NO_VERIFY=true\n")
        before = self.target.read_bytes()
        with self.assertRaises(ValueError):
            tc02_site.settings(self.target, "--follow-latest", "--ca-bundle", "missing.pem")
        self.assertEqual(before, self.target.read_bytes())
        tc02_site.settings(self.target, "--follow-latest")
        remaining = self.target.read_text()
        for key in (*self.pin, "GIT_SSL_NO_VERIFY"):
            self.assertFalse(any(line.startswith(key + "=") for line in remaining.splitlines()))
        for line in ("https_proxy='http://example.invalid:8080'", "UCM_NOTIFY_WHEN='off'",
                     "UCM_DAILY_INSECURE_DOWNLOADS='0'"):
            self.assertIn(line, remaining.splitlines())

    def test_existing_pin_switch_is_atomic(self):
        with patch.dict(os.environ, self.env, clear=True):
            tc02_site.configure(self.target)
        before = self.target.read_bytes()
        with self.assertRaisesRegex(ValueError, "已有固定"):
            tc02_site.settings(self.target, "--insecure-downloads", "--wheel-manifest-sha256", "a"*64)
        self.assertEqual(before, self.target.read_bytes())
        tc02_site.settings(self.target, "--insecure-downloads", "--pin-wheel", "0.1.0rc16")
        self.assertIn("UCM_DAILY_REPLAY_WHEEL='0.1.0rc16'", self.target.read_text())
        self.assertIn(wheel_catalog.pin("0.1.0rc16"), self.target.read_text())
        self.assertNotIn(self.candidate["manifest_sha256"], self.target.read_text())

    def test_old_duplicate_digest_cannot_override_pinned_version(self):
        with patch.dict(os.environ, self.env, clear=True):
            tc02_site.configure(self.target)
        other = wheel_catalog.pin("0.1.0rc16")
        self.target.write_text(f"UCM_DAILY_WHEEL_MANIFEST_SHA256='{other}'\n" + self.target.read_text())
        before = self.target.read_bytes()
        with self.assertRaisesRegex(ValueError, "已有固定"):
            tc02_site.settings(self.target, "--wheel-manifest-sha256", other)
        self.assertEqual(before, self.target.read_bytes())
        tc02_site.settings(self.target, "--wheel-manifest-sha256", self.candidate["manifest_sha256"])
        self.assertNotIn(other, self.target.read_text())

    def test_unknown_kit_version_does_not_change_site(self):
        with patch.dict(os.environ, dict(self.env, UCM_INSTALL_PIN_WHEEL="0.1.0rc99999"), clear=True):
            with self.assertRaisesRegex(ValueError, "未收录"):
                tc02_site.configure(self.target)
        self.assertEqual(self.target.read_bytes(), tc02_site.TEMPLATE.read_bytes())

    def test_pin_mismatch_preserves_template(self):
        env = dict(self.env, UCM_INSTALL_PUBLIC_PINS=json.dumps({"wheel": "a"*64}))
        with patch.dict(os.environ, env, clear=True), self.assertRaisesRegex(ValueError, "固定候选不一致"):
            tc02_site.configure(self.target)
        self.assertEqual(self.target.read_bytes(), tc02_site.TEMPLATE.read_bytes())

    def test_installed_preview_reports_pin_and_reserve_without_reading_cards(self):
        result = io.StringIO()
        with redirect_stdout(result), patch.object(nightly.trial_budget.subprocess, "check_output") as call:
            self.assertEqual(nightly.preview(self.path, env={**self.pin, **self.env}), 0)
        call.assert_not_called()
        plan = json.loads(result.getvalue())
        self.assertEqual(plan["selection"], {"source": "version", "version": self.candidate["version"]})
        self.assertEqual(plan["cases"]["TC-02"]["sharedHbmReserveGiB"], 8)
        self.assertNotIn(self.candidate["manifest_sha256"], result.getvalue())

    @patch.object(nightly, "describe_check", lambda *_: None)
    @patch.object(os, "umask", lambda *_: 0o077)
    def test_global_tls_override_is_discarded_only_for_readonly_replay(self):
        for settings, stripped in (({}, False), (self.pin, True), ({**self.pin, "UCM_AUTO_BUILD": "1"}, False)):
            bypass = {"GIT_SSL_NO_VERIFY": "true", "HARNESS_ALLOW_INSECURE_TLS": "1"}
            with patch.dict(os.environ, {**settings, **bypass, "UCM_DOCKER_WORK_ROOT": str(self.root)}, clear=True), patch.object(sys, "argv", ["nightly.py", str(self.path), "--check"]), \
                    patch.object(nightly.host_paths, "check_outputs", return_value=self.root), patch.object(nightly, "batch", return_value=2) as batch:
                self.assertEqual(nightly.main(), 2)
                for k in bypass:
                    self.assertEqual(k not in batch.call_args.args[2], stripped)

    def test_site_pin_cannot_authorize_release_or_another_product(self):
        selected = run_options.Selection().site_selection(self.pin)
        self.assertTrue(selected.trial and selected.wheel_only)
        self.assertEqual(selected.version, self.candidate["version"])
        self.assertEqual(selected.manifest, self.candidate["manifest_sha256"])
        for switch in ("UCM_AUTO_BUILD", "UCM_RC_PUBLISH"):
            with patch.object(nightly, "expand_case", side_effect=AssertionError("should not run")):
                self.assertEqual(nightly.batch(self.path, self.root, {**self.pin, switch: "1"}, check=True), 2)
                summary = json.loads((self.root / "summary.json").read_bytes())
                self.assertTrue(summary["trial"])
                self.assertIn("只读", summary["error"])

    def test_absent_or_invalid_pin_is_never_treated_as_latest(self):
        empty = run_options.Selection()
        self.assertIs(empty.site_selection({}), empty)
        for invalid in ("", "bad"):
            with self.assertRaisesRegex(ValueError, "SHA256"):
                empty.site_selection(dict(self.pin, UCM_DAILY_WHEEL_MANIFEST_SHA256=invalid))
        with self.assertRaisesRegex(ValueError, "--manifest"):
            run_options.Selection(manifest="a"*64).site_selection(self.pin)
        for override in (run_options.Selection(version="0.1.0rc1"), run_options.Selection(local="/local")):
            self.assertIs(override.site_selection(self.pin), override)


if __name__ == "__main__":
    unittest.main()
