"""Offline negative cases for the standalone A5 image and Mooncake lifecycle."""
import hashlib
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts/daily"), str(ROOT / "tasks/daily")]
import mooncake_master
import trial_image
import trial_mooncake


class TrialSupport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        out = redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def test_mooncake_uses_the_downloaded_debs_in_both_stages(self):
        # Jammy APT may look in its default cache even with explicit .deb arguments
        # and --no-download. Both stages must consume the same staged files directly.
        folder = ROOT / "docker/mooncake"
        build = (folder / "prepare-store.sh").read_text(encoding="utf-8")
        final = (folder / "Dockerfile.trial").read_text(encoding="utf-8")
        self.assertIn('Dir::Cache::archives="$stage/packages"', build)
        self.assertIn('--download-only --no-install-recommends "${missing[@]}"', build)
        self.assertLess(build.index("--download-only"), build.index('dpkg --install "$stage"/packages/*.deb'))
        self.assertIn('COPY --from=store_builder /opt/store-stage/ /tmp/kvclient-store-stage/', final)
        self.assertIn('if compgen -G "packages/*.deb"', final)
        self.assertIn('dpkg --install ./packages/*.deb', final)
        self.assertNotIn("apt-get install -y --no-download", build + final)

    def test_swr_resume_digest_and_redirect(self):
        def response(data, status=200, headers=None):
            buf = io.BytesIO(data)
            buf.status, buf.headers = status, headers or {}
            return buf

        block = b"abcdef"
        sha = hashlib.sha256(block).hexdigest()
        opened = Mock()
        opened.open.side_effect = [response(b'{"token":"T1"}'), response(block[:2]),
                                   response(b'{"token":"T2"}'), response(block[2:], 206, {"Content-Range": "bytes 2-5/6"})]
        with patch.object(trial_image.urllib.request, "build_opener", return_value=opened), \
                patch.object(trial_image.ssl, "create_default_context"), patch.object(trial_image.time, "sleep"):
            args = self.work, "sha256:" + sha, len(block)
            path = trial_image.fetch(*args, registry=trial_image.SWR_REGISTRY)
            self.assertEqual(path.read_bytes(), block)
            self.assertEqual(trial_image.fetch(*args, registry=trial_image.SWR_REGISTRY), path)
            self.assertEqual(opened.open.call_count, 4)
        request = opened.open.call_args_list[-1][0][0]
        self.assertEqual(request.get_header("Range"), "bytes=2-")
        self.assertEqual(request.get_header("Authorization"), "Bearer T2")
        redirect = trial_image._HTTPSOnly().redirect_request
        req = redirect(request, None, 302, "", {}, "https://object.invalid/signed")
        self.assertFalse(req.has_header("Authorization"))
        self.assertEqual(req.get_header("Range"), "bytes=2-")
        with self.assertRaises(ValueError):
            redirect(request, None, 302, "", {}, "http://object.invalid/file")

    def test_swr_server_ignoring_range_does_not_append_or_reuse(self):
        opened = Mock()
        first, second = io.BytesIO(b'{"token":"T1"}'), io.BytesIO(b"abc")
        second.status = 200
        opened.open.side_effect = [first, second]
        part = self.work / "blob.part"
        part.write_bytes(b"ab")
        with patch.object(trial_image.urllib.request, "build_opener", return_value=opened), \
                patch.object(trial_image.ssl, "create_default_context"), self.assertRaisesRegex(ValueError, "断点"):
            trial_image.swr_transfer(trial_image.SWR_ROOT + "/blobs/test", part, 3, None)
        self.assertEqual(part.read_bytes(), b"ab")

    def test_swr_wrong_digest_never_promotes(self):
        with patch.object(trial_image, "swr_transfer", side_effect=lambda url, part, size, ca: part.write_bytes(b"bad")):
            with self.assertRaisesRegex(ValueError, "摘要"):
                trial_image.fetch(self.work, "sha256:" + "1" * 64, 3, registry=trial_image.SWR_REGISTRY)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_store_builder_extends_the_selected_engine_and_keeps_proxy_out_of_argv(self):
        import os
        base = {"RootFS": {"Layers": ["a", "b"]}}
        child = {"Id": "sha256:" + "a" * 64, "RootFS": {"Layers": ["a", "b", "store"]}}
        ca = self.work / "site.pem"
        ca.write_text("-----BEGIN CERTIFICATE-----\nYWJj\n-----END CERTIFICATE-----\n")

        def build(cmd, cwd, **kwargs):
            self.assertEqual(cmd[:2], ["docker", "build"])
            self.assertNotIn("private.example", str(cmd))
            self.assertIn("MC_SHA=" + "1" * 40, cmd)
            self.assertEqual((cwd / "roots.pem").read_bytes(), ca.read_bytes())
            self.assertTrue((cwd / "Dockerfile.trial").is_file())

        with (patch.dict(os.environ, {"UCM_CA_BUNDLE": str(ca), "https_proxy": "https://private.example"}),
              patch.object(subprocess, "run", side_effect=build),
              patch.object(subprocess, "check_output", return_value=json.dumps([base, child])) as inspect):
            self.assertEqual(trial_mooncake.build_store("engine", "dest", "1" * 40), child["Id"])
            base["RootFS"]["Layers"] = ["other"]
            inspect.return_value = json.dumps([base, child])
            with self.assertRaisesRegex(ValueError, "继承"):
                trial_mooncake.build_store("engine", "dest", "1" * 40)

    def test_only_this_master_is_stopped_on_trial_error(self):
        path = mooncake_master.configure(self.work, {}, 0)
        cid = "a" * 64
        calls = []

        def reply(cmd, **kwargs):
            calls.append(cmd)
            if cmd[1] == "create":
                self.assertNotIn("--privileged", cmd)
                self.assertNotIn("--device", cmd)
                self.assertNotEqual(cmd[-2], cmd[-1])
                self.assertIn("--metrics_host=127.0.0.1", cmd[-4])
                self.assertIn('--metrics_port="$2"', cmd[-4])
                return cid
            owner = calls[0][calls[0].index("--label") + 1].split("=")[1]
            return f"{cid} {owner} true"

        def run(cmd, **kwargs):
            calls.append(cmd)

        with patch.object(subprocess, "check_output", side_effect=reply), \
                patch.object(subprocess, "run", side_effect=run), patch.object(mooncake_master.preflight, "master"):
            with self.assertRaisesRegex(RuntimeError, "request failed"):
                with mooncake_master.master("sha256:" + "0" * 64, path):
                    raise RuntimeError("request failed")
        self.assertEqual([c for c in calls if c[1] == "rm"], [["docker", "rm", "--force", cid]])
        self.assertEqual(calls[-2][1], "logs")
        self.assertTrue((self.work / "master.log").is_file())

    def test_foreign_service_never_satisfies_master_check(self):
        path = mooncake_master.configure(self.work, {}, 0)
        cid = "c" * 64
        with patch.object(subprocess, "check_output", side_effect=[cid, f"{cid} somebody-else true"]), \
                patch.object(subprocess, "run") as run, patch.object(mooncake_master.preflight, "master") as probe:
            with self.assertRaisesRegex(ValueError, "启动失败"):
                with mooncake_master.master("sha256:" + "0" * 64, path):
                    self.fail("foreign master accepted")
            probe.assert_not_called()
            self.assertFalse(any(c.args[0][1] == "rm" for c in run.call_args_list))

    def test_remote_master_and_incomplete_cid_do_not_start(self):
        path = mooncake_master.configure(self.work, {}, 0)
        with patch.object(subprocess, "check_output", return_value="deadbeef"), patch.object(subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "完整容器"):
                with mooncake_master.master("sha256:" + "0" * 64, path):
                    self.fail("short ID accepted")
            path.write_text(json.dumps({"master_server_address": "192.0.2.3:2001"}))
            with self.assertRaises(ValueError):
                with mooncake_master.master("sha256:" + "0" * 64, path):
                    self.fail("remote master accepted")
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
