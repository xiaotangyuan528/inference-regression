"""No external fetches, services, credentials or image changes during code-only upgrade tests."""
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("site_update", ROOT / "deploy/daily/update_tc02.py")
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)


class Upgrade(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "existing"
        self.root.mkdir()
        self.site = self.base / "settings"
        self.site.mkdir()
        (self.site / "daily.env").write_text("UCM_NOTIFY_WHEN=off\n")
        (self.site / "nightly.json").write_text('{"mode":"script"}')
        (self.root / ".daily-deps").mkdir()
        (self.root / ".daily-deps/pyyaml.zip").write_bytes(b"parser")
        self.kit = self.base / "fixture.pyz"
        self.write_kit()

    def write_kit(self, digest=None, **pins):
        data = b"fake bundle"
        with ZipFile(self.kit, "w") as archive:
            archive.writestr("framework.bundle", data)
            archive.writestr("pins.json", json.dumps(dict(target="b"*40, wheel="a"*64, bases=["c"*40],
                              bundle=digest or sha256(data).hexdigest(), **pins)))

    def invoke(self, args, state="inactive", timer="inactive"):
        with (patch.object(sys, "argv", [str(self.kit)]), patch.object(update, "ROOT", self.root),
              patch.object(update, "SITE", self.site), patch.object(update.platform, "machine", return_value="aarch64"),
              patch.object(update.platform, "system", return_value="Linux"),
              patch.object(update.os, "geteuid", create=True, return_value=0),
              patch.object(update, "PARSER", sha256(b"parser").hexdigest()),
              patch.object(update, "upgrade") as change,
              patch.object(subprocess, "check_output", side_effect=[state, timer]),
              patch.object(subprocess, "run") as command):
            command.return_value.returncode = 0
            self.assertEqual(update.main(args), 0)
            return change.called, [c.args[0][2:] for c in command.call_args_list]

    def test_install_never_runs_the_service_implicitly(self):
        self.assertEqual(self.invoke([]), (True, []))
        self.assertEqual(self.invoke(["--verify-only"]), (False, []))
        with self.assertRaisesRegex(ValueError, "请单独使用"):
            self.invoke(["--verify-only", "--run"])
        with self.assertRaisesRegex(ValueError, "未空闲"):
            self.invoke(["--run"], state="activating")
        self.write_kit("0"*64)
        with self.assertRaisesRegex(ValueError, "校验失败"):
            self.invoke(["--run"])

    def test_explicit_launch_uses_normal_preflight_service_and_trusted_manifest(self):
        changed, commands = self.invoke(["--notify", "off", "--import-https-proxy", "--insecure-downloads", "--run"])
        self.assertTrue(changed)
        self.assertEqual(commands, [["settings", "--notify", "off", "--import-https-proxy", "--insecure-downloads",
                                     "--wheel-manifest-sha256", "a"*64], ["manual"]])

    def test_expanded_archive_and_pyz_share_the_same_trust_checks(self):
        with ZipFile(self.kit) as archive:
            for name in ("pins.json", "framework.bundle"):
                (self.base / name).write_bytes(archive.read(name))
        target = self.base / "framework-commit.txt"
        target.write_text("b" * 40)
        self.assertEqual(update.read_kit(self.base), update.read_kit(self.kit))
        target.write_text("c" * 40)
        with self.assertRaisesRegex(ValueError, "提交不一致"):
            update.read_kit(self.base)
        target.write_text("b" * 40)
        (self.base / "framework.bundle").write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "校验失败"):
            update.read_kit(self.base)

    def test_kit_switches_only_known_versions_and_latest_requires_tls(self):
        self.write_kit(versions=["0.1.0rc16"])
        self.assertEqual(self.invoke(["--pin-wheel", "0.1.0rc16", "--insecure-downloads", "--run"]),
                         (True, [["settings", "--pin-wheel", "0.1.0rc16", "--insecure-downloads"], ["manual"]]))
        self.assertEqual(self.invoke(["--follow-latest"]), (True, [["settings", "--follow-latest"]]))
        for opts in (["--pin-wheel", "0.1.0rc17"], ["--follow-latest", "--insecure-downloads"],
                     ["--verify-only", "--pin-wheel", "0.1.0rc16"]):
            with self.assertRaises(ValueError):
                self.invoke(opts)

    def test_two_pins_only_apply_to_explicit_public_downloads(self):
        self.write_kit(mooncake="c"*64)
        self.assertEqual(self.invoke([]), (True, []))
        self.assertEqual(self.invoke(["--insecure-downloads"]), (True, [
            ["settings", "--insecure-downloads", "--wheel-manifest-sha256", "a"*64,
             "--mooncake-manifest-sha256", "c"*64]]))
        self.write_kit(mooncake="unexpected")
        with self.assertRaisesRegex(ValueError, "校验失败"):
            self.invoke(["--insecure-downloads"])

    def test_multi_case_upgrade_accepts_only_distinct_absolute_targets(self):
        changed, commands = self.invoke(["--case-model", "TC-02=/data/mini", "--case-model", "TC-03=/data/glm"])
        self.assertTrue(changed)
        self.assertFalse(commands)
        for args in (["--case-model", "TC-02=relative"], ["--case-model", "TC-02=/a", "--case-model", "TC-02=/b"],
                     ["--case-model", "TC-02=/a", "--verify-only"]):
            with self.assertRaises(ValueError):
                self.invoke(args)

    def test_add_case_requires_a_pinned_image_and_absolute_model(self):
        args = ["--add-case", "TC-01", "sha256:" + "d"*64, "/home/models/ds"]
        for invalid in (args + ["--verify-only"], [*args[:2], "latest", args[-1]],
                        args[:-1] + ["relative"], args[:-1] + ["/parent/../other"]):
            with self.assertRaises(ValueError):
                self.invoke(invalid)

    def test_site_plan_checks_only_packaged_names_and_never_mixes_actions(self):
        for key in ("", "../local", "/tmp/local", "with space", "path.json"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "--site-plan"):
                self.invoke(["--site-plan", key])
        with self.assertRaisesRegex(ValueError, "请单独使用"):
            self.invoke(["--site-plan", "a5-daily", "--verify-only"])
        with self.assertRaises(SystemExit):
            self.invoke(["--site-plan", "a5-daily", "--model", "/tmp/other"])

    def test_add_case_requires_idle_timer_and_backs_up_original_files(self):
        args = ["--add-case", "TC-01", "sha256:" + "d"*64, "/home/models/ds"]
        stat = Path.stat

        def owner(path, *args, **kw):
            info = stat(path, *args, **kw)
            if path == self.site / "daily.env":
                from types import SimpleNamespace
                return SimpleNamespace(st_uid=0, st_mode=0o100600)
            return info

        with patch.object(Path, "stat", owner), patch.object(update, "git", side_effect=["c"*40, ""]):
            with self.assertRaisesRegex(ValueError, "kvclient-daily.timer"):
                self.invoke(args, timer="active")
            self.assertEqual(list(self.site.glob(".before-upgrade-*")), [])
            self.assertEqual(self.invoke(args), (True, []))
        backup, = self.site.glob(".before-upgrade-*")
        self.assertEqual((backup / "revision").read_text().strip(), "c"*40)
        for file in ("daily.env", "nightly.json"):
            self.assertEqual((backup / file).read_bytes(), (self.site / file).read_bytes())

    def test_builder_accepts_manifest_pin_before_parsing_arguments(self):
        usage = subprocess.check_output(
            [sys.executable, str(ROOT / "scripts/daily/package_tc02.py"), "--help"], text=True)
        self.assertIn("--wheel-manifest-sha256", usage)
        self.assertIn("--mooncake-manifest-sha256", usage)

    @unittest.skipUnless(shutil.which("git"), "needs local Git")
    def test_fast_forward_is_repeatable_and_refuses_foreign_or_dirty_checkout(self):
        repo = self.base / "source"
        repo.mkdir()
        update.git(repo, "init", "-q")
        update.git(repo, "config", "user.name", "offline-test")
        update.git(repo, "config", "user.email", "offline@example.invalid")
        (repo / ".gitignore").write_text(".daily-deps/\n")
        update.git(repo, "add", ".gitignore")
        update.git(repo, "commit", "-qm", "initial")
        initial = update.git(repo, "rev-parse", "HEAD")
        client = self.base / "client"
        update.git(repo, "clone", "-q", "--no-local", str(repo), str(client))
        (repo / "new.txt").write_text("upgrade\n")
        update.git(repo, "add", "new.txt")
        update.git(repo, "commit", "-qm", "update")
        target = update.git(repo, "rev-parse", "HEAD")
        bundle = self.base / "source.bundle"
        update.git(repo, "bundle", "create", str(bundle), "HEAD")
        data = bundle.read_bytes()
        with self.assertRaises(ValueError):
            update.upgrade(client, target, data)
        with self.subTest(approved_base=initial):
            extra = client / "local-change"
            extra.write_text("preserve me")
            with self.assertRaises(ValueError):
                update.upgrade(client, target, data, bases=[initial])
            self.assertEqual(extra.read_text(), "preserve me")
            extra.unlink()
            with self.assertRaises(ValueError):
                update.upgrade(client, "1"*40, data, bases=[initial])
            self.assertEqual(update.git(client, "rev-parse", "HEAD"), initial)
            for _ in range(2):
                update.upgrade(client, target, data, bases=[initial])
                self.assertEqual(update.git(client, "rev-parse", "HEAD"), target)
                self.assertEqual((client / "new.txt").read_text(), "upgrade\n")
