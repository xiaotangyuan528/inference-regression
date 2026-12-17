"""Acceptance setup must not print site credentials or widen the rollout."""
import contextlib
import io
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


class Site(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.env = dict(UCM_NOTIFY_WHEN="always", UCM_DSH_API_KEY="example-key",
                        UCM_DSH_MODEL="example", UCM_DSH_UPSTREAM="https://example.invalid/v1/messages",
                        UCM_XIAOLUBAN_RECEIVER="user", UCM_XIAOLUBAN_TOKEN="example-token")

    @unittest.skipUnless(os.name == "posix", "Linux file owner and modes")
    def test_script_installer_only_prompts_for_notification_and_ca(self):
        (self.folder / "nightly.json").write_text('{"version":2, "mode":"script"}')
        env_file = self.folder / "daily.env"
        env_file.write_bytes(site.TEMPLATE.read_bytes())
        env_file.chmod(0o600)
        with (patch.object(sys.stdin, "isatty", return_value=True),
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

    def test_script_mode_keeps_notification_mandatory(self):
        values = {k: v for k, v in self.env.items() if not k.startswith("UCM_DSH_")}
        site.validate_site(values, "script")
        with self.assertRaisesRegex(ValueError, "UCM_XIAOLUBAN_TOKEN"):
            site.validate_site(dict(values, UCM_XIAOLUBAN_TOKEN=""), "script")
        with self.assertRaisesRegex(ValueError, "UCM_DSH_API_KEY"):
            site.validate_site(values, "dsh")

    def test_policy_and_endpoint(self):
        site.validate_site(self.env)
        for name, value in (("UCM_NOTIFY_WHEN", "failure"), ("UCM_XIAOLUBAN_RECEIVER", ""),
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
        with (patch.object(sys.stdin, "isatty", return_value=True),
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
