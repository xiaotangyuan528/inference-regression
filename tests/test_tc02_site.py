"""Acceptance setup must not print site credentials or widen the rollout."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import tc02_site as site
import site_layout


class Site(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.env = dict(UCM_NOTIFY_WHEN="always", UCM_DSH_API_KEY="example-key",
                        UCM_DSH_MODEL="example", UCM_DSH_UPSTREAM="https://example.invalid/v1/messages",
                        UCM_XIAOLUBAN_RECEIVER="user", UCM_XIAOLUBAN_TOKEN="example-token")

    @unittest.skipUnless(os.name == "posix", "Linux file owner and modes")
    def test_nightly_window_edits_only_wait_policy_with_idempotent_backup(self):
        path = self.folder / "nightly.json"
        template = site.plans.read(ROOT / "config/a5-ucm-site.json")
        original = {k: v for k, v in template.items() if k not in ("build_wait_seconds", "build_poll_seconds")}
        raw = json.dumps(original).encode()
        path.write_bytes(raw)
        path.chmod(0o640)
        env = {"UCM_DAILY_WHEEL_CHANNEL": "nightly"}
        with patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(io.StringIO()) as out:
            site.nightly_window(path, "18000", "600")
            site.nightly_window(path, "18000", "600")
        self.assertEqual(out.getvalue().count("WINDOW_BACKUP="), 1)
        self.assertIn("NIGHTLY_WINDOW=ready", out.getvalue())
        backup, = self.folder.glob(".nightly-before-window-*")
        self.assertEqual(backup.read_bytes(), raw)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        self.assertEqual(site.plans.read(path), template)
        with contextlib.redirect_stdout(io.StringIO()) as plan:
            self.assertEqual(site.nightly.preview(path, env=env), 0)
        plan = json.loads(plan.getvalue())
        self.assertEqual(plan["scheduledCases"], ["TC-02", "TC-01"])
        self.assertEqual(plan["budget"]["buildWaitSeconds"], 18000)
        self.assertEqual(plan["budget"]["configuredSeconds"], 37200)

    @unittest.skipUnless(os.name == "posix", "Linux file owner and modes")
    def test_nightly_window_rejects_wrong_channel_out_of_budget_or_non_regular_site(self):
        path = self.folder / "nightly.json"
        raw = (ROOT / "config/a5-ucm-site.json").read_bytes()
        path.write_bytes(raw)
        path.chmod(0o600)
        for channel, wait, poll in (("candidate", "18000", "600"), ("nightly", "18000", "299"),
                                    ("nightly", "18000", "601"), ("nightly", "299", "300"),
                                    ("nightly", "70000", "600")):
            with patch.dict(os.environ, {"UCM_DAILY_WHEEL_CHANNEL": channel}, clear=True), self.assertRaises(ValueError):
                site.nightly_window(path, wait, poll)
        link = self.folder / "link.json"
        link.symlink_to(path)
        with patch.dict(os.environ, {"UCM_DAILY_WHEEL_CHANNEL": "nightly"}, clear=True), self.assertRaises(ValueError):
            site.nightly_window(link, "12000", "300")
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(list(self.folder.glob(".nightly-before-window-*")), [])

    @unittest.skipUnless(os.name == "posix", "Linux file owner and modes")
    def test_dispatch_verify_before_opt_in_and_downgrade(self):
        config = self.folder / "nightly.json"
        config.write_bytes((ROOT / "config/a5-ucm-site.json").read_bytes())
        path = self.folder / "daily.env"
        original = "UCM_DAILY_WHEEL_CHANNEL=nightly\nUCM_NOTIFY_WHEN=off\n"
        path.write_text(original)
        path.chmod(0o600)
        token = path.with_name("github-nightly-dispatch.token")
        with patch.dict(os.environ, {"UCM_DAILY_WHEEL_CHANNEL": "nightly"}, clear=True), \
                patch.object(sys.stdin, "isatty", return_value=True), \
                patch.object(site.getpass, "getpass", return_value="secret-1"), \
                patch.object(site.nightly_github, "metadata_reader"), \
                patch.object(site.nightly_wheel, "api", return_value=[]), \
                patch.object(site.nightly_dispatch, "configure") as check, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            check.side_effect = ValueError("wrong permissions")
            with self.assertRaisesRegex(ValueError, "wrong permissions"):
                site.github_dispatch(path, "operator")
            self.assertFalse(token.exists())
            self.assertEqual(path.read_text(), original)
            check.side_effect = None
            site.github_dispatch(path, "operator")
            check.assert_called_with(self.folder, "secret-1", chip="A5")
            self.assertIn("UCM_DAILY_NIGHTLY_DISPATCH='1'", path.read_text())
            self.assertIn(str(token), path.read_text())
            self.assertEqual(token.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("secret-1", out.getvalue() + path.read_text())
            site.github_dispatch(path, "--disable")
            self.assertNotIn("DISPATCH", path.read_text())
            self.assertIn(str(token), path.read_text())
            site.github_dispatch(path, "operator")
            site.github_read(path, "operator")
            self.assertNotIn("DISPATCH", path.read_text())
            self.assertIn("github-nightly-read.token", path.read_text())
            config.write_bytes((ROOT / "config/a2-site.json").read_bytes())
            site.github_dispatch(path, "operator")
            check.assert_called_with(self.folder, "secret-1", chip="A2")
            self.assertIn("UCM_DAILY_NIGHTLY_DISPATCH='1'", path.read_text())
            with patch.object(site.plans, "load", return_value=dict(environment="a2", build_wait_seconds=0)), \
                    self.assertRaisesRegex(ValueError, "等包窗口"):
                site.github_dispatch(path, "operator")

    @unittest.skipUnless(os.name == "posix", "Linux file owner and modes")
    def test_readonly_nightly_token_install_rotate_disable_and_rollback(self):
        config = self.folder / "nightly.json"
        config.write_bytes((ROOT / "config/a5-ucm-site.json").read_bytes())
        original = config.read_bytes()
        env_file = self.folder / "daily.env"
        env_file.write_text("UCM_DAILY_WHEEL_CHANNEL=nightly\nUCM_NOTIFY_WHEN=off\n")
        env_file.chmod(0o600)
        token = self.folder / "github-nightly-read.token"
        with patch.dict(os.environ, {"UCM_DAILY_WHEEL_CHANNEL": "nightly"}, clear=True), \
                patch.object(sys.stdin, "isatty", return_value=True) as tty, \
                patch.object(site.getpass, "getpass", return_value="secret-1") as prompt, \
                patch.object(site.nightly_github, "metadata_reader") as reader, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            reader.return_value.return_value = b"[]"
            site.github_read(env_file, "operator")
            reader.assert_called_once_with("operator", "xiaotangyuan528/unified-cache-management", token="secret-1")
            self.assertTrue(reader.return_value.call_args.args[0].startswith("https://api.github.com/repos/"))
            self.assertEqual(token.stat().st_mode & 0o777, 0o600)
            self.assertEqual(token.read_text(), "secret-1\n")
            self.assertIn("GITHUB_READ=ready", out.getvalue())
            stored = env_file.read_bytes()
            self.assertIn(b"UCM_DAILY_GITHUB_USER='operator'", stored)
            self.assertIn(b"UCM_NOTIFY_WHEN=off", stored)
            self.assertNotIn(b"secret-", stored)
            prompt.return_value = "secret-2"
            reader.return_value.return_value = b"{}"
            with self.assertRaises(ValueError):
                site.github_read(env_file, "operator")
            reader.return_value.return_value = b"[]"
            with patch.object(site, "save_settings", side_effect=OSError), self.assertRaises(OSError):
                site.github_read(env_file, "operator")
            self.assertEqual(env_file.read_bytes(), stored)
            self.assertEqual(token.read_text(), "secret-1\n")
            site.github_read(env_file, "operator")
            self.assertEqual(token.read_text(), "secret-2\n")
            self.assertEqual(env_file.read_bytes(), stored)
            tty.return_value = False
            prompt.reset_mock()
            with self.assertRaisesRegex(ValueError, "交互终端"):
                site.github_read(env_file, "operator")
            site.github_read(env_file, "--disable")
            prompt.assert_not_called()
            self.assertNotIn("UCM_DAILY_GITHUB", env_file.read_text())
            self.assertNotIn("secret-", out.getvalue())
            self.assertEqual(config.read_bytes(), original)

    @unittest.skipUnless(os.name == "posix", "Linux file owner and modes")
    def test_nightly_config_and_switches_preserve_other_site_options(self):
        (self.folder / "nightly.json").write_bytes((ROOT / "config/single-image-site.json").read_bytes())
        env_file = self.folder / "daily.env"
        env_file.write_bytes(site.TEMPLATE.read_bytes())
        env_file.chmod(0o600)
        with patch.dict(os.environ, {"UCM_INSTALL_NIGHTLY": "1", "UCM_INSTALL_UNATTENDED": "1",
                                     "UCM_INSTALL_NOTIFY": "off"}, clear=True):
            site.configure(env_file)
            self.assertIn("UCM_DAILY_WHEEL_CHANNEL='nightly'", env_file.read_text())
        site.settings(env_file, "--pin-wheel", "0.1.0rc13")
        self.assertIn("UCM_DAILY_WHEEL_CHANNEL='candidate'", env_file.read_text())
        self.assertIn("UCM_DAILY_REPLAY_WHEEL='0.1.0rc13'", env_file.read_text())
        with env_file.open("a") as stream:
            stream.write("UCM_CANDIDATE_MIRROR='https://example.org/cache'\n")
            stream.write("https_proxy='http://proxy.invalid'\n")
        site.settings(env_file, "--nightly")
        text = env_file.read_text()
        for key in ("UCM_DAILY_REPLAY_WHEEL", "UCM_CANDIDATE_MIRROR", "UCM_DAILY_WHEEL_MANIFEST_SHA256"):
            self.assertFalse(any(line.startswith(key+"=") for line in text.splitlines()))
        for key in ("UCM_RC_PUBLISH", "UCM_AUTO_BUILD", "UCM_DAILY_INSECURE_DOWNLOADS"):
            self.assertIn(key + "='0'", text)
        self.assertIn("https_proxy='http://proxy.invalid'", text)
        self.assertIn("UCM_DAILY_WHEEL_CHANNEL='nightly'", text)
        self.assertIn("UCM_NOTIFY_WHEN='off'", text)
        site.settings(env_file, "--follow-latest")
        self.assertIn("UCM_DAILY_WHEEL_CHANNEL='candidate'", env_file.read_text())
        self.assertEqual(env_file.stat().st_mode & 0o777, 0o600)

    @unittest.skipUnless(os.name == "posix", "Linux site layout")
    def test_first_install_schedule_cannot_be_changed_by_environment_after_binding(self):
        for nightly in (True, False):
            checkout = self.folder / f"root-{nightly}"
            dest = checkout / "deploy/daily"
            dest.mkdir(parents=True)
            for name in ("kvclient-daily.timer", "kvclient-nightly.timer", "kvclient-daily.service"):
                (dest / name).write_bytes((ROOT / "deploy/daily" / name).read_bytes())
            config = self.folder / f"site-{nightly}"
            with patch.dict(os.environ, UCM_INSTALL_NIGHTLY=str(int(nightly))):
                site_layout.bind(checkout, config)
            with patch.dict(os.environ, UCM_INSTALL_NIGHTLY=str(int(not nightly))):
                site_layout.bind(checkout, config)
                timer = site_layout.render(checkout, config, "kvclient-daily.timer")
                self.assertIn("03:00:00 Asia/Shanghai" if nightly else "01:00:00", timer)
                self.assertIn("Unit=kvclient-daily.service", timer)
                service = site_layout.render(checkout, config, "kvclient-daily.service")
                self.assertIn(str(config / "daily.env"), service)
                self.assertIn("scripts/daily/nightly.py", service)

    @unittest.skipUnless(os.name == "posix", "Linux file owner and modes")
    def test_script_installer_only_prompts_for_notification_and_ca(self):
        (self.folder / "nightly.json").write_text('{"version":2, "mode":"script"}')
        env_file = self.folder / "daily.env"
        env_file.write_bytes(site.TEMPLATE.read_bytes())
        env_file.chmod(0o600)
        with (patch.dict(os.environ, UCM_INSTALL_NOTIFY="always"),
              patch.object(sys.stdin, "isatty", return_value=True),
              patch("builtins.input", side_effect=["user", ""]) as prompts,
              patch.object(site.getpass, "getpass", return_value="example-token") as secret):
            site.configure(env_file)
            site.configure(env_file)
        self.assertEqual(prompts.call_count, 2)
        secret.assert_called_once()
        self.assertIn("小鲁班", secret.call_args.args[0])
        self.assertIn("UCM_DSH_API_KEY=\n", env_file.read_text())
        self.assertIn("UCM_XIAOLUBAN_TOKEN='example-token'", env_file.read_text())
        self.assertEqual(site.plans.execution_mode(site.site_template()), "script")
        with patch.dict(os.environ, UCM_INSTALL_MODE="dsh"):
            self.assertEqual(site.plans.execution_mode(site.site_template()), "dsh")

    def test_first_install_network_policy_is_private_and_only_for_public_artifacts(self):
        (self.folder / "nightly.json").write_text('{"version":2,"mode":"script"}')
        env_file = self.folder / "daily.env"
        env_file.write_bytes(site.TEMPLATE.read_bytes())
        env_file.chmod(0o600)
        pins = {"wheel": "a"*64, "mooncake": "b"*64}
        output = io.StringIO()
        with (patch.dict(os.environ, UCM_INSTALL_IMPORT_PROXY="1", UCM_INSTALL_NOTIFY="off",
                         https_proxy="http://private-value@example.invalid:8080",
                         UCM_INSTALL_PUBLIC_PINS=json.dumps(pins)),
              patch.object(sys.stdin, "isatty", return_value=True), patch("builtins.input", return_value=""),
              contextlib.redirect_stdout(output)):
            site.configure(env_file)
        self.assertNotIn("private-value", output.getvalue())
        self.assertEqual(env_file.stat().st_mode & 0o777, 0o600)
        values = dict(line.split("=", 1) for line in env_file.read_text().splitlines()
                      if "=" in line and not line.startswith("#"))
        values = {k: v.strip("'") for k, v in values.items()}
        self.assertIn("private-value", values["https_proxy"])
        self.assertEqual(site.public_downloads.settings(values, pins), pins)
        self.assertNotIn("GIT_SSL_NO_VERIFY", values)

    def test_install_only_requires_selected_pins_for_public_downloads(self):
        settings = {site.public_downloads.SWITCH: "1", site.public_downloads.PINS["wheel"]: "a" * 64}
        site.verify_install_pins(settings, site.plans.site_config(site.site_template()))
        mixed = site.plans.site_config(dict(site.site_template(), enabled_cases=["TC-02", "TC-03"]))
        with self.assertRaisesRegex(ValueError, "MOONCAKE"):
            site.verify_install_pins(settings, mixed)
        site.verify_install_pins({}, mixed)
        site.verify_install_pins(dict(settings, UCM_DAILY_MOONCAKE_MANIFEST_SHA256="b"*64), mixed)

    def test_first_network_settings_reject_bad_input_before_deployment(self):
        with patch.dict(os.environ, clear=True):
            os.environ["https_proxy"] = "http://example.invalid"
            self.assertEqual(site.first_network_settings(), {})
            for pins in ({}, {"wheel": "bad"}, {"other": "a"*64}, {"wheel": 16}, []):
                with patch.dict(os.environ, UCM_INSTALL_PUBLIC_PINS=json.dumps(pins)):
                    with self.assertRaisesRegex(ValueError, "候选清单"):
                        site.inputs(self.folder / "nightly.json")
            with patch.dict(os.environ, UCM_INSTALL_IMPORT_PROXY="1", https_proxy="http://bad'@host"):
                with self.assertRaisesRegex(ValueError, "https_proxy"):
                    site.site_inputs(self.folder / "nightly.json")

    @unittest.skipUnless(os.name == "posix", "Linux file owner and modes")
    def test_installer_and_settings_follow_the_channel_without_foreign_secrets(self):
        config = self.folder / "nightly.json"
        config.write_text('{"version":2,"mode":"script"}')
        env = self.folder / "daily.env"
        env.write_bytes(site.TEMPLATE.read_bytes())
        env.chmod(0o600)
        with (patch.dict(os.environ, {"UCM_INSTALL_NOTIFY": "always", "UCM_INSTALL_NOTIFY_CHANNEL": "outbox",
                                      "UCM_INSTALL_UNATTENDED": "1"}, clear=True),
              patch("builtins.input", side_effect=AssertionError("local channel needs no user input")),
              patch.object(site.getpass, "getpass", side_effect=AssertionError("no secret for outbox"))):
            site.configure(env)
            self.assertIn("UCM_NOTIFY_CHANNEL='outbox'", env.read_text())
            self.assertIn("UCM_NOTIFY_WHEN='always'", env.read_text())
            with (patch.dict(os.environ, UCM_NOTIFY_WHEN="always", UCM_NOTIFY_CHANNEL="outbox"),
                  self.assertRaisesRegex(ValueError, "送达")):
                site.verify(config, "drill")
            site.settings(env, "--notify-channel", "xiaoluban", "--notify", "off")
            self.assertIn("UCM_NOTIFY_CHANNEL='xiaoluban'", env.read_text())
            self.assertEqual(env.read_text().count("UCM_NOTIFY_CHANNEL="), 1)
            self.assertIn("UCM_NOTIFY_WHEN='off'", env.read_text())

    def test_channel_adapter_declares_fields_and_no_unknown_channel_is_accepted(self):
        with patch.dict(os.environ, UCM_INSTALL_NOTIFY_CHANNEL="missing"):
            with self.assertRaisesRegex(ValueError, "--notify-channel"):
                site.first_network_settings()
        adapter = site.channels.Channel("third.py", (site.channels.Credential("THIRD_SECRET", "key"),))
        with patch.dict(site.channels.CHANNELS, {"third": adapter}):
            values = {"UCM_NOTIFY_CHANNEL": "third", "UCM_NOTIFY_WHEN": "always"}
            self.assertEqual(site.channels.channel(values).collect(self.fail, lambda _: " secret "),
                             {"THIRD_SECRET": "secret"})
            self.assertNotIn("UCM_XIAOLUBAN_TOKEN", site.channels.environment(dict(values, UCM_XIAOLUBAN_TOKEN="x")))

    def test_enabled_notification_requires_credentials_in_script_mode(self):
        site.validate_site({"UCM_NOTIFY_WHEN": "off"}, "script")
        site.validate_site(dict(self.env, UCM_NOTIFY_WHEN="failure"), "script")
        values = {k: v for k, v in self.env.items() if not k.startswith("UCM_DSH_")}
        site.validate_site(values, "script")
        with self.assertRaisesRegex(ValueError, "UCM_XIAOLUBAN_TOKEN"):
            site.validate_site(dict(values, UCM_XIAOLUBAN_TOKEN=""), "script")
        with self.assertRaisesRegex(ValueError, "UCM_DSH_API_KEY"):
            site.validate_site(values, "dsh")

    @unittest.skipUnless(os.name == "posix", "Linux file owner and modes")
    def test_disabled_is_default_without_secret_prompt_and_drill_requires_receipts(self):
        config = self.folder / "nightly.json"
        config.write_text('{"version":2, "mode":"script"}')
        target = self.folder / "daily.env"
        target.write_bytes(site.TEMPLATE.read_bytes())
        target.chmod(0o600)
        with (patch.dict(os.environ, {"UCM_NOTIFY_WHEN": "off"}, clear=True),
              patch.object(sys.stdin, "isatty", return_value=True),
              patch("builtins.input", return_value="") as prompts,
              patch.object(site.getpass, "getpass") as secrets):
            site.configure(target)
            self.assertIn("UCM_NOTIFY_WHEN='off'", target.read_text())
            prompts.assert_called_once()
            secrets.assert_not_called()
            site.verify(config, "check")
            with patch.object(site.nightly, "expand_case"):
                site.verify(config, "manual")
            with self.assertRaisesRegex(ValueError, "always"):
                site.verify(config, "drill")

    @unittest.skipUnless(os.name == "posix", "Linux file owner and modes")
    def test_site_update_is_private_repeatable_and_preserves_other_fields(self):
        target = self.folder / "daily.env"
        target.write_text("# keep\nUCM_XIAOLUBAN_TOKEN='secret-token'\nUCM_NOTIFY_WHEN='always'\n"
                          "UCM_DAILY_ARCHIVE=/data/reports\nhttps_proxy=http://old.invalid:3128\n")
        target.chmod(0o600)
        out = io.StringIO()
        proxy = "http://user:pass%40word@proxy.invalid:8000"
        args = ("--notify", "off", "--import-https-proxy", "--insecure-downloads", "--wheel-manifest-sha256", "a"*64)
        with (patch.dict(os.environ, {"HTTPS_PROXY": proxy}, clear=True), contextlib.redirect_stdout(out)):
            site.settings(target, *args)
            updated = target.read_text()
            site.settings(target, *args)
            self.assertEqual(updated, target.read_text())
            site.settings(target, "--verify-downloads", "--notify", "failure")
        for item in (proxy, "pass%40word", "secret-token"):
            self.assertNotIn(item, out.getvalue())
        self.assertEqual(updated.count("https_proxy="), 1)
        self.assertIn("https_proxy='" + proxy + "'", updated)
        self.assertIn("UCM_DAILY_INSECURE_DOWNLOADS='1'", updated)
        self.assertIn("UCM_NOTIFY_WHEN='off'", updated)
        self.assertIn("# keep\nUCM_XIAOLUBAN_TOKEN='secret-token'\nUCM_DAILY_ARCHIVE=/data/reports", updated)
        self.assertIn("UCM_DAILY_INSECURE_DOWNLOADS='0'", target.read_text())
        self.assertIn("UCM_NOTIFY_WHEN='failure'", target.read_text())
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    @unittest.skipUnless(os.name == "posix", "Linux file owner and modes")
    def test_explicit_download_settings_retire_only_site_tls_exceptions(self):
        target = self.folder / "daily.env"
        for flag in ("--insecure-downloads", "--verify-downloads"):
            target.write_text("GIT_SSL_NO_VERIFY=true\nHARNESS_ALLOW_INSECURE_TLS=1\n"
                              "UCM_CA_BUNDLE=/opt/company-ca.pem\n# keep TLS notes\n")
            target.chmod(0o600)
            site.settings(target, "--notify", "off")
            self.assertIn("GIT_SSL_NO_VERIFY=true", target.read_text())
            site.settings(target, flag)
            updated = target.read_text()
            self.assertNotIn("GIT_SSL_NO_VERIFY", updated)
            self.assertNotIn("HARNESS_ALLOW_INSECURE_TLS", updated)
            self.assertIn("UCM_CA_BUNDLE=/opt/company-ca.pem\n# keep TLS notes", updated)

    @unittest.skipUnless(os.name == "posix", "Linux file owner and modes")
    def test_invalid_update_never_partially_changes_site_or_echoes_credentials(self):
        target = self.folder / "daily.env"
        raw = "UCM_NOTIFY_WHEN=always\n"
        target.write_text(raw)
        target.chmod(0o600)
        for proxy in ("", "http://proxy.invalid:secret", "http://secret@proxy.invalid\nBAD=1", "file:///secret"):
            with patch.dict(os.environ, {"https_proxy": proxy}, clear=True), self.assertRaises(ValueError) as exc:
                site.settings(target, "--notify", "off", "--import-https-proxy")
            self.assertNotIn("secret", str(exc.exception))
        with self.assertRaises(ValueError):
            site.settings(target, "--insecure-downloads", "--wheel-manifest-sha256", "invalid")
        self.assertEqual(target.read_text(), raw)
        target.chmod(0o644)
        with self.assertRaises(ValueError):
            site.settings(target, "--notify", "off")

    def test_policy_and_endpoint(self):
        site.validate_site(self.env)
        for name, value in (("UCM_NOTIFY_WHEN", "invalid"), ("UCM_XIAOLUBAN_RECEIVER", ""),
                            ("UCM_XIAOLUBAN_TOKEN", " "), ("UCM_RC_PUBLISH", "1"),
                            ("UCM_DSH_UPSTREAM", "https://example.invalid:example-key/v1/messages"),
                            ("UCM_DSH_UPSTREAM", "https://example.invalid/v1/chat/completions"),
                            ("UCM_AUTO_BUILD", "1"), ("UCM_CA_BUNDLE", str(self.folder))):
            with self.assertRaises(ValueError) as err:
                site.validate_site(dict(self.env, **{name: value}))
            self.assertNotIn("example-key", str(err.exception))

    @unittest.skipUnless(os.name == "posix", "Linux file owner and modes")
    def test_setup_protects_credentials_and_preserves_existing_settings(self):
        (self.folder / "nightly.json").write_text('{"version":2}')
        env_file = self.folder / "daily.env"
        env_file.write_bytes(site.TEMPLATE.read_bytes())
        env_file.chmod(0o600)
        stream = io.StringIO()
        prompts = [self.env["UCM_DSH_UPSTREAM"], "example", "user", ""]
        with (patch.dict(os.environ, UCM_INSTALL_NOTIFY="always"),
              patch.object(sys.stdin, "isatty", return_value=True),
              patch("builtins.input", side_effect=prompts),
              patch.object(site.getpass, "getpass", side_effect=["example-key", "example-token"]),
              contextlib.redirect_stdout(stream)):
            site.configure(env_file)
            content = env_file.read_text()
            site.configure(env_file)
        self.assertEqual(content, env_file.read_text())
        self.assertEqual(env_file.stat().st_mode & 0o777, 0o600)
        for value in ["example-key", "example-token"]:
            self.assertNotIn(value, stream.getvalue())
            self.assertEqual(content.count(value), 1)
        self.assertIn("UCM_AUTO_BUILD=0", content)
        self.assertIn("UCM_RC_PUBLISH=0", content)
        env_file.chmod(0o644)
        with self.assertRaises(ValueError):
            site.configure(env_file)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux build wrapper")
    def test_offline_image_does_not_build_from_corrupt_inputs_or_move_existing_tags(self):
        src = self.folder / "docker"
        src.write_text("""#!/bin/bash
case "$1 $2 $3" in
  "image inspect occupied") exit 0 ;;
  "image inspect free") exit 1 ;;
  "image inspect sha256:"*) echo "$ENGINE_IMAGE linux/arm64" ;;
  "image inspect kvclient-local-base:"*) echo "$ENGINE_IMAGE" ;;
  *) touch "$MARKER"; exit 9 ;;
esac
""")
        src.chmod(0o700)
        build = self.folder / "unexpected"
        env = dict(os.environ, PATH=str(self.folder) + ":" + os.environ["PATH"],
                   UCM_DAILY_TOOLS_DIR=str(self.folder), ENGINE_IMAGE="sha256:" + "e"*64,
                   MARKER=str(build))
        for name in ("node-v24.22.3-linux-arm64.tar.gz", "dsh-0.2.2-rc.1-linux-arm64.tar.gz",
                     "wrapt-1.17.2-cp312-cp312-manylinux_2_17_aarch64.manylinux2014_aarch64.whl",
                     "dsh.sha256"):
            (self.folder / name).write_text("a"*64)
        for tag, reason in [("occupied", "already exists"), ("free", "FAILED")]:
            result = subprocess.run(["bash", "scripts/build-daily-image.sh"], cwd=ROOT,
                                    env=dict(env, OUTPUT_IMAGE=tag, LC_ALL="C"),
                                    capture_output=True, text=True, timeout=20)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(reason, result.stdout + result.stderr)
            self.assertFalse(build.exists())
