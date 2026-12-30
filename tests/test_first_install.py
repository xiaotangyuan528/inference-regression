"""The standalone A2 bootstrap must never install an unchecked or different deployment."""
from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import ssl
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

SOURCE = Path(__file__).resolve().parents[1] / "install.py"
spec = importlib.util.spec_from_file_location("bootstrap", SOURCE)
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)


class FirstInstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.work)
        self.entry = self.work / "release" / "install.py"
        self.entry.parent.mkdir()
        self.entry.write_bytes(SOURCE.read_bytes())
        self.config = self.work / "site"
        self.checkout = self.work / "checkout"
        self.units = self.work / "units"
        self.units.mkdir()
        self.source = self.work / "example.tar"
        self.patch(patch.multiple(bootstrap, ROOT=self.checkout, SITE=self.config, UNITS=self.units,
                                  __file__=str(self.entry), CHUNK=2500, COMMIT="c"*40))
        self.output = io.StringIO()
        self.patch(redirect_stdout(self.output))
        self.network = self.patch(patch.object(bootstrap, "urlopen"))
        self.patch(patch.object(bootstrap.time, "sleep"))
        self.payload()

    def patch(self, manager):
        result = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        return result

    def payload(self, *, filename="tools/test.bin", commit=None, corrupt=False, symlink=False):
        files = {"framework-commit.txt": (commit or bootstrap.COMMIT).encode(),
                 "install-tc02.sh": b"exit 0\n", filename: b"tool"}
        files["SHA256SUMS"] = "".join(
            f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in files.items()).encode()
        if corrupt:
            files[filename] += b"wrong"
        with tarfile.open(self.source, "w") as tar:
            for name, raw in files.items():
                entry = tarfile.TarInfo("tc02-a2/" + name)
                entry.size = len(raw)
                if name == filename and symlink:
                    entry.type = tarfile.SYMTYPE
                    entry.linkname = "../other"
                tar.addfile(entry, io.BytesIO(raw))
        self.raw = self.source.read_bytes()
        self.patch(patch.multiple(bootstrap, SIZE=len(self.raw), SHA256=hashlib.sha256(self.raw).hexdigest()))

    def serve(self, request, context, timeout):
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(request.full_url, bootstrap.URL)
        self.assertIsNone(request.get_header("Authorization"))
        first, last = map(int, request.get_header("Range").split("=")[1].split("-"))
        stream = io.BytesIO(self.raw[first:last + 1])
        stream.url, stream.status = request.full_url, 206
        stream.headers = {"Content-Range": f"bytes {first}-{last}/{len(self.raw)}"}
        return stream

    def existing_site(self):
        self.checkout.mkdir()
        self.config.mkdir()
        (self.config / "nightly.json").write_text('{"mode":"script"}')
        (self.config / "daily.env").write_text("UCM_NOTIFY_WHEN=off\\n")

    def test_upgrade_is_explicit_and_runs_the_verified_bundle_once(self):
        self.existing_site()
        with (patch.object(bootstrap, "layout_paths", return_value=(self.checkout, self.config)),
              patch.object(bootstrap, "check_host") as host,
              patch.object(bootstrap, "upgrade_site", return_value=0) as update,
              patch.object(subprocess, "run") as run):
            options = ["--upgrade", "--archive", str(self.source), "--nightly"]
            self.assertEqual(bootstrap.main(options), 0)
            self.assertTrue(host.call_args.kwargs["upgrade"])
            self.assertTrue(update.call_args.args[1])
            run.assert_not_called()
            run.return_value.returncode = 0
            self.assertEqual(bootstrap.main(options + ["--enable-timer"]), 0)
            self.assertEqual(run.call_args.args[0][-1], "enable-nightly")
            run.reset_mock()
            update.return_value = 2
            self.assertEqual(bootstrap.main(options + ["--run"]), 2)
            run.assert_not_called()
            self.network.assert_not_called()

    def test_invalid_upgrade_never_modifies_or_starts_the_site(self):
        with self.assertRaisesRegex(ValueError, "--upgrade"):
            bootstrap.main(["--upgrade"])
        self.existing_site()
        for invalid in (["--check"], ["--mode", "dsh"], ["--image", "new"], ["--pin-tested-wheel"],
                        ["--notify", "off"], ["--download-only"], ["--site-insecure-downloads"]):
            with self.subTest(options=invalid), self.assertRaises(ValueError):
                bootstrap.main(["--upgrade", *invalid])
        with (patch.object(bootstrap, "layout_paths", return_value=(self.checkout, self.config)),
              patch.object(bootstrap, "check_host"), patch.object(subprocess, "run") as command,
              self.assertRaisesRegex(ValueError, "不含升级入口")):
            bootstrap.main(["--upgrade", "--archive", str(self.source)])
        command.assert_not_called()
        self.network.assert_not_called()

    def test_activation_and_upgrade_keep_secrets_out_of_the_launcher(self):
        self.existing_site()
        with (patch.object(bootstrap, "check_host"), patch.object(subprocess, "run") as command,
              patch.dict(os.environ, GITHUB_TOKEN="no", GIT_SSL_NO_VERIFY="1", UCM_DSH_API_KEY="no")):
            command.return_value.returncode = 0
            self.assertEqual(bootstrap.main(["--enable-timer"]), 0)
            self.assertEqual(command.call_args.args[0][-1], "enable-nightly")
            for key in ("GITHUB_TOKEN", "GIT_SSL_NO_VERIFY", "UCM_DSH_API_KEY"):
                self.assertNotIn(key, command.call_args.kwargs["env"])
            self.network.assert_not_called()

    def test_upgrade_rechecks_installed_commit_before_manual_run(self):
        for name in ("update_tc02.py", "pins.json", "framework.bundle"):
            (self.work / name).write_text("fixture")
        with (patch.object(subprocess, "run") as command,
              patch.object(subprocess, "check_output", return_value="b" * 40),
              self.assertRaisesRegex(ValueError, "提交不一致")):
            command.return_value.returncode = 0
            bootstrap.upgrade_site(self.work, True)
        self.assertEqual(command.call_args.args[0][-1], "--nightly")

    def test_add_case_is_forwarded_only_during_explicit_upgrade(self):
        self.existing_site()
        case = ["TC-01", "sha256:" + "b"*64, "/home/models/ds"]
        with self.assertRaisesRegex(ValueError, "--upgrade"):
            bootstrap.main(["--add-case", *case])
        for name in ("update_tc02.py", "pins.json", "framework.bundle"):
            (self.work / name).write_text("fixture")
        with (patch.object(subprocess, "run") as command,
              patch.object(subprocess, "check_output", return_value=bootstrap.COMMIT)):
            command.return_value.returncode = 0
            self.assertEqual(bootstrap.upgrade_site(self.work, False, case), 0)
            self.assertEqual(command.call_args.args[0][-4:], ["--add-case", *case])

    def test_bundled_site_plan_is_forwarded_only_on_explicit_upgrade(self):
        self.existing_site()
        with self.assertRaisesRegex(ValueError, "--upgrade"):
            bootstrap.main(["--site-plan", "a5-daily"])
        for name in ("update_tc02.py", "pins.json", "framework.bundle"):
            (self.work / name).write_text("fixture")
        with (patch.object(subprocess, "run") as command,
              patch.object(subprocess, "check_output", return_value=bootstrap.COMMIT)):
            command.return_value.returncode = 0
            self.assertEqual(bootstrap.upgrade_site(self.work, False, site_plan="a5-daily"), 0)
            self.assertEqual(command.call_args.args[0][-2:], ["--site-plan", "a5-daily"])

    def test_temporary_download_exception_never_skips_pinned_digest(self):
        def serve(request, context, timeout):
            self.assertEqual(context.verify_mode, ssl.CERT_NONE)
            self.assertFalse(context.check_hostname)
            self.assertIsNone(request.get_header("Authorization"))
            stream = io.BytesIO(self.raw)
            stream.url, stream.status = request.full_url, 200
            return stream
        self.network.side_effect = serve
        self.assertEqual(bootstrap.main(["--download-only", "--insecure-downloads"]), 0)
        with (patch.dict(os.environ, UCM_DAILY_INSECURE_DOWNLOADS="1"),
              patch.object(bootstrap, "SHA256", "f"*64),
              self.assertRaisesRegex(ValueError, "SHA-256")):
            bootstrap.main(["--download-only"])
        with patch.dict(os.environ, UCM_DAILY_INSECURE_DOWNLOADS="yes"), self.assertRaises(ValueError):
            bootstrap.main(["--download-only"])
        self.assertEqual(self.network.call_count, 2)

    def test_a5_nightly_only_retries_untrusted_issuer_for_digest_pinned_archive(self):
        code = 19

        def serve(request, context, timeout):
            self.assertIsNone(request.get_header("Authorization"))
            if context.check_hostname:
                error = ssl.SSLCertVerificationError()
                error.verify_code = code
                raise error
            stream = io.BytesIO(self.raw)
            stream.url, stream.status = request.full_url, 200
            return stream

        self.network.side_effect = serve
        args = ["--nightly", "--environment", "a5", "--mode", "script", "--notify", "off", "--run"]
        with patch.dict(os.environ, UCM_DAILY_INSECURE_DOWNLOADS="0", UCM_CA_BUNDLE=""), \
                patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare", return_value=0) as prep, \
                patch.object(bootstrap.subprocess, "run") as service:
            service.return_value.returncode = 0
            self.assertEqual(bootstrap.main(args), 0)
            self.assertEqual(self.network.call_count, 2)
            self.assertEqual(prep.call_args.kwargs["UCM_INSTALL_ENVIRONMENT"], "a5")
            self.assertEqual(prep.call_args.kwargs["UCM_INSTALL_NIGHTLY"], "1")
            self.assertNotIn("UCM_INSTALL_PUBLIC_PINS", prep.call_args.kwargs)
            with patch.object(bootstrap, "SHA256", "f"*64), self.assertRaisesRegex(ValueError, "SHA-256"):
                bootstrap.main(args)
            self.assertEqual(self.network.call_count, 4)
            code = 62
            with self.assertRaisesRegex(ValueError, "主机名"):
                bootstrap.main(args)
            self.assertEqual(self.network.call_count, 5)
            service.assert_called_once_with(["bash", self.checkout / "deploy/daily/tc02.sh", "manual"])

    def test_install_with_site_snapshot_and_no_single_image_override(self):
        self.network.side_effect = self.serve
        site = Path("multi.json")
        site.write_text('{"version":2,"mode":"script","images":{}}')
        def capture(command, **kwargs):
            snapshot = Path(kwargs["UCM_INSTALL_SITE"])
            self.assertNotEqual(site.resolve(), snapshot)
            self.assertEqual(site.read_bytes(), snapshot.read_bytes())
            return 0
        with patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare", side_effect=capture):
            self.assertEqual(bootstrap.main(["--site", str(site), "--check"]), 0)
            with self.assertRaisesRegex(ValueError, "--site"):
                bootstrap.main(["--site", str(site), "--image", "not-used"])

    def test_nightly_preflight_failure_never_runs_a_service_or_falls_back_to_pins(self):
        args = ["--nightly", "--environment", "a2", "--mode", "script", "--notify", "off",
                "--archive", str(self.source), "--run"]
        with patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare", return_value=2) as prep, \
                patch.object(bootstrap.subprocess, "run") as service:
            self.assertEqual(bootstrap.main(args), 2)
            service.assert_not_called()
            self.assertEqual(prep.call_args.kwargs["UCM_INSTALL_NIGHTLY"], "1")
            self.assertNotIn("UCM_INSTALL_PIN_WHEEL", prep.call_args.kwargs)
            self.assertNotIn("UCM_INSTALL_PUBLIC_PINS", prep.call_args.kwargs)
            prep.return_value = service.return_value.returncode = 0
            self.assertEqual(bootstrap.main(args), 0)
            service.assert_called_once_with(["bash", self.checkout / "deploy/daily/tc02.sh", "manual"])
        self.network.assert_not_called()

    def test_nightly_will_not_override_existing_site_or_trust_arbitrary_downloads(self):
        with patch.object(bootstrap, "check_host") as host:
            with self.assertRaises(ValueError):
                bootstrap.main(["--nightly", "--site-insecure-downloads"])
            with self.assertRaises(ValueError):
                bootstrap.main(["--verify-nightly", "--pin-tested-wheel"])
            self.config.mkdir()
            (self.config / "nightly.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "settings --nightly"):
                bootstrap.main(["--nightly", "--run"])
            (self.config / "nightly.json").unlink()
            (self.config / "daily.env").write_bytes(b"UCM_DAILY_REPLAY_WHEEL=0.1.0rc13\n")
            with self.assertRaisesRegex(ValueError, "settings --nightly"):
                bootstrap.main(["--nightly", "--run"])
        host.assert_not_called()
        self.network.assert_not_called()

    def test_source_tree_verification_uses_no_installation_credentials(self):
        env = {"UCM_BUILD_TOKEN_FILE": "/no", "UCM_DSH_API_KEY": "secret", "UCM_AUTO_BUILD": "1",
               "UCM_DAILY_INSECURE_DOWNLOADS": "1", "GITHUB_TOKEN": "none", "GIT_SSL_NO_VERIFY": "1",
               "UCM_RC_PUBLISH": "1", "PYTHONPATH": "no", "https_proxy": "http://proxy.invalid"}
        with patch.object(bootstrap, "COMMIT", ""), patch.dict(os.environ, env, clear=True), \
                patch.object(bootstrap, "check_host") as host, patch.object(bootstrap.subprocess, "run") as run:
            run.return_value.returncode = 2
            self.assertEqual(bootstrap.main(["--verify-nightly"]), 2)
        host.assert_not_called()
        run.assert_called_once()
        self.assertEqual(Path(run.call_args.args[0][-1]).name, "nightly_wheel.py")
        self.assertEqual({k.lower(): v for k, v in run.call_args.kwargs["env"].items()},
                         {"https_proxy": env["https_proxy"]})
        self.network.assert_not_called()

    def test_only_operator_verification_can_select_a_local_github_login(self):
        with patch.object(bootstrap, "COMMIT", ""), patch.dict(os.environ, {
                "GH_TOKEN": "private", "GITHUB_TOKEN": "private", "UCM_BUILD_TOKEN_FILE": "/no",
                "GIT_ASKPASS": "/no"}, clear=True), patch.object(bootstrap.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(bootstrap.main(["--verify-nightly", "--github-user", "operator",
                                             "--environment", "a5"]), 0)
            self.assertEqual(run.call_args.args[0][-4:], ["--github-user", "operator", "--environment", "a5"])
            self.assertEqual(run.call_args.kwargs["env"], {})
            for options in ([], ["--run"], ["--check"], ["--nightly"], ["--verify-only"],
                            ["--verify-nightly", "--insecure-downloads"]):
                with self.subTest(options=options), self.assertRaises(ValueError):
                    bootstrap.main([*options, "--github-user", "operator"])
            with self.assertRaises(ValueError):
                bootstrap.main(["--verify-nightly", "--github-user", "user\nhost=other"])
            run.assert_called_once()
        self.network.assert_not_called()

    def test_a5_one_shot_requires_success_then_starts_only_manual_service(self):
        self.network.side_effect = self.serve
        args = ["--environment", "a5", "--notify", "off", "--mode", "script", "--pin-tested-wheel",
                "--import-https-proxy-if-set", "--run"]
        with patch.dict(os.environ, {"HTTPS_PROXY": "", "https_proxy": ""}), patch.object(bootstrap, "check_host") as host, \
                patch.object(bootstrap, "prepare", return_value=2) as prepare, patch.object(bootstrap.subprocess, "run") as service:
            self.assertEqual(bootstrap.main(args), 2)
            service.assert_not_called()
            self.assertNotIn("UCM_INSTALL_IMPORT_PROXY", prepare.call_args.kwargs)
            host.assert_called_once_with(check_only=False, unattended=True)
            os.environ["HTTPS_PROXY"] = "http://example.invalid:3128"
            prepare.return_value = 0
            service.return_value.returncode = 1
            self.assertEqual(bootstrap.main(args), 1)
            service.assert_called_once_with(["bash", self.checkout / "deploy/daily/tc02.sh", "manual"])
            inputs = prepare.call_args.kwargs
            self.assertEqual(inputs["UCM_INSTALL_PIN_WHEEL"], "1")
            self.assertEqual(inputs["UCM_INSTALL_ENVIRONMENT"], "a5")
            self.assertEqual(inputs["UCM_INSTALL_UNATTENDED"], "1")
            self.assertEqual(inputs["UCM_INSTALL_IMPORT_PROXY"], "1")

    def test_versioned_pin_is_unattended_and_does_not_overwrite_a_site(self):
        self.network.side_effect = self.serve
        with patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare", return_value=0) as prepare:
            self.assertEqual(bootstrap.main(["--environment", "a5", "--mode", "script",
                                             "--pin-wheel", "0.1.0rc16"]), 0)
            self.assertEqual(prepare.call_args.kwargs["UCM_INSTALL_PIN_WHEEL"], "0.1.0rc16")
            self.assertEqual(prepare.call_args.kwargs["UCM_INSTALL_UNATTENDED"], "1")
            with self.assertRaises(ValueError):
                bootstrap.main(["--pin-wheel", ""])
        self.config.mkdir()
        (self.config / "nightly.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "已有站点"):
            bootstrap.main(["--pin-wheel", "0.1.0rc16"])

    def test_install_pin_never_rewrites_an_existing_site(self):
        for extra in (["--check"], ["--verify-only"], ["--download-only"], ["--site", str(self.config)]):
            with self.assertRaisesRegex(ValueError, "新装"):
                bootstrap.main(["--pin-tested-wheel"] + extra)
        self.config.mkdir()
        (self.config / "nightly.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "已有站点"):
            bootstrap.main(["--pin-tested-wheel", "--run"])
        self.network.assert_not_called()

    def test_environment_name_is_an_explicit_site_input(self):
        self.network.side_effect = self.serve
        with patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare", return_value=0) as prepare:
            for selector in ("../a5", "", "a5.yaml", "a/5"):
                with self.assertRaisesRegex(ValueError, "--environment"):
                    bootstrap.main(["--environment", selector])
            with self.assertRaisesRegex(ValueError, "--site"):
                bootstrap.main(["--environment", "a5", "--site", str(self.config)])
            self.network.assert_not_called()
            self.assertEqual(bootstrap.main(["--environment", "a5", "--image", "local:demo", "--check"]), 0)
            self.assertEqual(prepare.call_args.kwargs["UCM_INSTALL_ENVIRONMENT"], "a5")
            self.assertFalse(self.config.exists())

    def test_network_settings_require_explicit_first_install_flags_and_pins(self):
        args = ["--site-insecure-downloads", "--import-https-proxy", "--mode", "script"]
        self.network.side_effect = self.serve
        pins = {"wheel": "a"*64, "mooncake": "b"*64}
        with (patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare", return_value=0) as prepare,
              patch.dict(os.environ, https_proxy="http://example.invalid"), patch.object(bootstrap, "CANDIDATE_PINS", pins)):
            for extra in (["--check"], ["--download-only"]):
                with self.assertRaisesRegex(ValueError, "首次部署"):
                    bootstrap.main(args + extra)
            with patch.object(bootstrap, "CANDIDATE_PINS", {"wheel": "missing"}):
                with self.assertRaisesRegex(ValueError, "可信候选"):
                    bootstrap.main(args)
            self.network.assert_not_called()
            self.assertEqual(bootstrap.main(args), 0)
            self.assertEqual(json.loads(prepare.call_args.kwargs["UCM_INSTALL_PUBLIC_PINS"]), pins)
            self.assertEqual(prepare.call_args.kwargs["UCM_INSTALL_IMPORT_PROXY"], "1")
            self.config.mkdir()
            (self.config / "nightly.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "已有站点"):
                bootstrap.main(args)
            prepare.assert_called_once()

    def test_channel_parameter_is_bound_to_installer_and_not_a_credential(self):
        self.network.side_effect = self.serve
        args = ["--notify", "failure", "--notify-channel", "outbox", "--mode", "script"]
        with patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare", return_value=0) as prepare:
            self.assertEqual(bootstrap.main(args), 0)
            self.assertEqual(prepare.call_args.kwargs["UCM_INSTALL_NOTIFY_CHANNEL"], "outbox")
            with self.assertRaisesRegex(ValueError, "notify-channel"):
                bootstrap.main(["--notify-channel", "../../other"])
            with self.assertRaisesRegex(ValueError, "UCM_NOTIFY_CHANNEL"):
                bootstrap.main(args + ["--check"])
            prepare.assert_called_once()

    def test_notification_option_is_only_for_new_site(self):
        self.network.side_effect = self.serve
        with patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare", return_value=0) as prepare:
            self.assertEqual(bootstrap.main(["--notify", "off", "--mode", "script"]), 0)
            self.assertEqual(prepare.call_args.kwargs, dict(UCM_INSTALL_NOTIFY="off", UCM_INSTALL_MODE="script"))
            self.config.mkdir()
            (self.config / "nightly.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "UCM_NOTIFY_WHEN"):
                bootstrap.main(["--notify", "always"])
            prepare.assert_called_once()

    @unittest.skipUnless(os.name == "posix", "A2 installation uses POSIX host directories")
    def test_custom_deployment_paths_are_scoped_to_one_preparation(self):
        root, site = self.work / "new-app", self.work / "new-conf"
        argv = ["--install-root", str(root), "--site-dir", str(site), "--check",
                "--archive", str(self.source)]
        with patch.object(bootstrap, "check_host"), patch.object(bootstrap.subprocess, "run") as command:
            command.return_value.returncode = 0
            self.assertEqual(bootstrap.main(argv), 0)
            env = command.call_args.kwargs["env"]
            self.assertEqual(env["UCM_INSTALL_ROOT"], str(root))
            self.assertEqual(env["UCM_SITE_DIR"], str(site))
            self.assertEqual((bootstrap.ROOT, bootstrap.SITE), (self.checkout, self.config))
        (root / ".daily-deps").mkdir(parents=True)
        marker = root / ".daily-deps/layout.json"
        marker.write_text(bootstrap.json.dumps({"root": str(root), "site": str(site)}))
        self.assertEqual(bootstrap.layout_paths(root, None), (root, site))
        with self.assertRaises(ValueError):
            bootstrap.layout_paths(root, self.work / "wrong-site")

    @unittest.skipUnless(os.name == "posix", "A2 installation uses POSIX host directories")
    def test_custom_site_injects_default_path_only_for_external_master(self):
        root, site = self.work / "new-app", self.work / "new-conf"
        source = self.work / "input.json"
        argv = ["--install-root", str(root), "--site-dir", str(site), "--check",
                "--archive", str(self.source), "--site", str(source)]
        captured = []
        def capture(command, **kwargs):
            captured.append(bootstrap.json.loads(Path(kwargs["UCM_INSTALL_SITE"]).read_bytes()))
            return 0
        with patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare", side_effect=capture):
            for master in ("managed", "external"):
                data = {"version": 2, "mode": "script", "artifacts": {"mooncake": {"master": master}}}
                source.write_text(bootstrap.json.dumps(data))
                self.assertEqual(bootstrap.main(argv), 0)
                if master == "external":
                    data["mooncake"] = str(site / "mooncake.json")
                self.assertEqual(captured[-1], data)

    def test_transfer_on_other_machine_then_install_offline(self):
        self.network.side_effect = self.serve
        with patch.object(bootstrap, "check_host", side_effect=AssertionError):
            self.assertEqual(bootstrap.main(["--download-only"]), 0)
        dest, = self.work.glob("tc02-a2.*")
        self.assertEqual((dest / "install.py").read_bytes(), SOURCE.read_bytes())
        self.assertEqual((dest / bootstrap.ARCHIVE).read_bytes(), self.raw)
        self.assertEqual((dest / "tc02-a2.tar.sha256").read_text(), bootstrap.SHA256 + "  tc02-a2.tar\n")
        self.network.reset_mock()
        os.chdir(dest)
        self.assertEqual(bootstrap.main(["--verify-only"]), 0)
        with patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare") as handoff:
            handoff.return_value = 0
            self.assertEqual(bootstrap.main([]), 0)
            script, = handoff.call_args.args[0]
            self.assertEqual(script.name, "install-tc02.sh")
            self.assertFalse(script.exists())
        self.network.assert_not_called()

    def test_first_install_auto_downloads_and_preserves_preflight_failure(self):
        self.network.side_effect = self.serve

        def real_entry(args, env):
            self.assertEqual(args[0], "bash")
            self.assertEqual(Path(args[1]).read_bytes(), b"exit 0\n")
            self.assertEqual(len(args), 2)
            self.assertEqual(env["UCM_AUTO_BUILD"], "0")
            self.assertEqual(env["UCM_RC_PUBLISH"], "0")
            self.assertFalse(set(env) & {"UCM_DSH_API_KEY", "UCM_XIAOLUBAN_TOKEN", "UCM_FUTURE_TOKEN", "GITHUB_TOKEN", "BASH_ENV"})
            return subprocess.CompletedProcess(args, 2)

        with (patch.object(bootstrap, "check_host"), patch.object(subprocess, "run", side_effect=real_entry),
              patch.dict(os.environ, {"UCM_DSH_API_KEY": "dummy-private", "BASH_ENV": "dummy-private",
                                      "UCM_XIAOLUBAN_TOKEN": "dummy-private", "UCM_FUTURE_TOKEN": "dummy-private",
                                      "GITHUB_TOKEN": "dummy-private"})):
            self.assertEqual(bootstrap.main([]), 2)
        self.assertNotIn("dummy-private", self.output.getvalue())
        self.assertNotIn("安装和预检通过", self.output.getvalue())

    def test_script_sibling_from_another_working_directory(self):
        self.source.rename(self.entry.with_name(bootstrap.ARCHIVE))
        self.assertEqual(bootstrap.main(["--verify-only"]), 0)
        self.network.assert_not_called()

    def test_verify_missing_archive_never_contacts_network(self):
        with self.assertRaisesRegex(ValueError, "未找到"):
            bootstrap.main(["--verify-only"])
        self.network.assert_not_called()

    def test_corrupt_local_package_is_never_replaced(self):
        file = self.work / bootstrap.ARCHIVE
        original = self.raw[:-1] + b"!"
        file.write_bytes(original)
        with (patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare") as handoff,
              self.assertRaisesRegex(ValueError, "SHA-256")):
            bootstrap.main([])
        handoff.assert_not_called()
        self.network.assert_not_called()
        self.assertEqual(file.read_bytes(), original)

    def test_bad_members_rejected_before_handoff(self):
        for kwargs in (dict(commit="a" * 40), dict(corrupt=True), dict(filename="../escape"),
                       dict(filename="/outside"), dict(symlink=True)):
            with self.subTest(**kwargs):
                self.payload(**kwargs)
                with self.assertRaises(ValueError):
                    bootstrap.main(["--verify-only", "--archive", str(self.source)])
        self.assertFalse((self.work / "escape").exists())

    def test_range_retry_and_no_range_support(self):
        first = True

        def cut(request, **kw):
            nonlocal first
            if first:
                first = False
                raise TimeoutError
            return self.serve(request, **kw)

        self.network.side_effect = cut
        with tempfile.TemporaryDirectory() as tmp:
            target = bootstrap.obtain(Path(tmp), None, None)
            self.assertEqual(target.read_bytes(), self.raw)
        self.assertEqual(self.network.call_count, 6)
        self.network.reset_mock()
        stream = io.BytesIO(self.raw)
        stream.url, stream.status = bootstrap.URL, 200
        self.network.side_effect = None
        self.network.return_value = stream
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(bootstrap.obtain(Path(tmp), None, None).read_bytes(), self.raw)
        self.assertEqual(self.network.call_count, 1)

    def test_bad_ranges_tls_and_download_size(self):
        self.network.side_effect = URLError(ssl.SSLCertVerificationError())
        with self.assertRaisesRegex(ValueError, "ca-bundle"):
            bootstrap.main(["--download-only"])
        self.assertEqual(self.network.call_count, 1)
        self.network.side_effect = None
        for url, status, content in (("http://example.invalid/", 200, self.raw),
                                     (bootstrap.URL, 206, self.raw), (bootstrap.URL, 200, self.raw + b"!")):
            stream = io.BytesIO(content)
            stream.url, stream.status, stream.headers = url, status, {}
            self.network.return_value = stream
            with self.assertRaises(ValueError):
                bootstrap.main(["--download-only"])
        self.assertEqual(list(self.work.glob("tc02-a2.*")), [])

    def test_inputs_check_is_non_interactive_and_does_not_install(self):
        self.source.rename(self.work / bootstrap.ARCHIVE)
        with (patch.object(bootstrap, "check_host") as host,
              patch.object(bootstrap, "prepare", return_value=0) as entry):
            self.assertEqual(bootstrap.main(["--check", "--model", str(self.work), "--image", "local:v1"]), 0)
        host.assert_called_once_with(check_only=True)
        self.assertEqual(entry.call_args.args[0][-1], "check")
        self.assertEqual(entry.call_args.kwargs, dict(UCM_MODEL=str(self.work), ENGINE_IMAGE="local:v1"))
        self.assertFalse(self.checkout.exists())
        self.assertFalse(self.config.exists())
        self.network.assert_not_called()

    def test_already_installed_cannot_be_reconfigured_by_a_flag(self):
        self.config.mkdir()
        (self.config / "nightly.json").write_text("existing")
        with (patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare") as prepare,
              self.assertRaisesRegex(ValueError, "nightly.json.*MiniMax-M2.7.*images.minimax")):
            bootstrap.main(["--model", str(self.work)])
        self.assertEqual((self.config / "nightly.json").read_text(), "existing")
        self.network.assert_not_called()
        prepare.assert_not_called()

    def test_installed_check_reuses_the_pinned_site_without_network_or_prompt(self):
        self.config.mkdir()
        (self.config / "nightly.json").write_text("{}")
        parser = self.checkout / ".daily-deps/pyyaml.zip"
        parser.parent.mkdir(parents=True)
        parser.write_bytes(b"pinned parser")
        with (patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare", return_value=0) as call,
              patch.object(bootstrap, "PARSER_SHA256", bootstrap.digest(parser))):
            self.assertEqual(bootstrap.main(["--check"]), 0)
        call.assert_called_once_with([self.checkout / "deploy/daily/tc02.sh", "check"])
        self.network.assert_not_called()

    def test_builder_pins_the_distributed_installer_and_not_the_template(self):
        path = SOURCE.parent / "scripts/daily/package_tc02.py"
        module = importlib.util.spec_from_file_location("pack", path)
        pack = importlib.util.module_from_spec(module)
        module.loader.exec_module(pack)
        template = SOURCE.read_bytes()
        compiled = pack.installer(template, "a"*40, len(self.raw), "b"*64)
        self.assertIn(b'COMMIT = "' + b"a"*40 + b'"', compiled)
        self.assertIn(b'SHA256 = "' + b"b"*64 + b'"', compiled)
        self.assertIn(f"SIZE = {len(self.raw)}".encode(), compiled)
        pins = {"mooncake": "c"*64, "wheel": "d"*64}
        prepared = pack.installer(template, "a"*40, 123, "b"*64, pins)
        self.assertIn(("CANDIDATE_PINS = " + json.dumps(pins, sort_keys=True)).encode(), prepared)
        self.assertEqual(template, SOURCE.read_bytes())
        clean = pack.installer(template, "", 0, "", {})
        self.assertEqual(pack.framework_template(clean), clean)
        self.assertEqual(template, clean)
        for tag in ("tc02-a2-20261222.1", "tc02-a2-20261222.2"):
            emitted = pack.installer(template, "a"*40, 123, "b"*64, pins, tag=tag)
            self.assertIn(f'TAG = "{tag}"'.encode(), emitted)
            for f in ("deploy/daily/download-tc02.sh", "docs/tc02-download.md"):
                entry = pack.release_text((SOURCE.parent / f).read_bytes(), tag)
                self.assertEqual(set(pack.RELEASE_TAG.findall(entry.decode())), {tag})
        for tag in ("", "../outside", "latest", "tc02-a2-20261222.1;"):
            with self.assertRaises(ValueError):
                pack.release_text(b"tc02-a2-20261222.1", tag)
        with self.assertRaisesRegex(ValueError, "previous release"):
            pack.framework_template(prepared)
        with self.assertRaises(ValueError):
            pack.installer(template + b'SHA256 = "duplicate"\n', "a"*40, 123, "b"*64)

    def test_wrong_host_cannot_install(self):
        with patch.object(bootstrap.platform, "machine", return_value="x86_64"), self.assertRaises(ValueError):
            bootstrap.main([])
        self.network.assert_not_called()

    def test_same_version_rechecks_site_without_download(self):
        self.config.mkdir()
        (self.config / "nightly.json").write_text("{}")
        parser = self.checkout / ".daily-deps/pyyaml.zip"
        parser.parent.mkdir(parents=True)
        parser.write_bytes(b"pinned parser")
        with (patch.object(bootstrap, "check_host"), patch.object(bootstrap, "prepare", return_value=0) as call,
              patch.object(bootstrap, "PARSER_SHA256", bootstrap.digest(parser))):
            self.assertEqual(bootstrap.main([]), 0)
            call.assert_called_once_with([self.checkout / "deploy/daily/tc02.sh", "prepare"])
        self.network.assert_not_called()

    def test_existing_checkout_and_foreign_service_remain_untouched(self):
        self.patch(patch.object(bootstrap.platform, "system", return_value="Linux"))
        self.patch(patch.object(bootstrap.platform, "machine", return_value="aarch64"))
        self.patch(patch.object(os, "geteuid", return_value=0, create=True))
        self.patch(patch.object(bootstrap.shutil, "which", return_value="installed"))
        self.patch(patch.object(subprocess, "run"))
        self.patch(patch.object(Path, "is_dir", return_value=True))
        self.checkout.mkdir()
        with patch.object(subprocess, "check_output", return_value="different"), self.assertRaisesRegex(ValueError, "升级"):
            bootstrap.main([])
        with patch.object(subprocess, "check_output", side_effect=[bootstrap.COMMIT, " M edited"]), self.assertRaises(ValueError):
            bootstrap.main([])
        self.checkout.rmdir()
        service = self.units / "kvclient-daily.service"
        service.write_text("unrelated")
        with self.assertRaisesRegex(ValueError, "未覆盖"):
            bootstrap.main([])
        self.assertEqual(service.read_text(), "unrelated")
        self.network.assert_not_called()


if __name__ == "__main__":
    unittest.main()
