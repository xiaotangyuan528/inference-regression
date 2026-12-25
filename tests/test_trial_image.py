"""Manual trials can import the same public base without changing daemon settings."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/daily"))
import manual_trial
import trial_image


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


class TrialImage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.layer = b"test layer"
        self.key = digest(self.layer)
        self.blob = self.root / self.key[7:]
        self.part = self.blob.with_suffix(".part")
        self.config = b'{"architecture":"arm64","os":"linux"}'
        self.image = digest(self.config)
        self.manifest = json.dumps(dict(
            mediaType=trial_image.MANIFEST, config=dict(digest=self.image, size=len(self.config)),
            layers=[dict(digest=self.key, size=len(self.layer))])).encode()
        self.source = trial_image.REGISTRY + "@" + digest(self.manifest)
        self.meta = json.dumps([dict(Id=self.image, Architecture="arm64", Os="linux", Config={})]).encode()

    def fetch(self):
        return trial_image.fetch(self.root, self.key, len(self.layer))

    def test_cached_and_completed_partial_need_no_network(self):
        self.part.write_bytes(self.layer)
        with patch("subprocess.run") as run:
            self.assertEqual(self.fetch(), self.blob)
            self.assertFalse(self.part.exists())
            self.assertEqual(self.fetch().read_bytes(), self.layer)
            run.assert_not_called()

    def test_redirect_larger_than_tiny_blob_still_checks_exact_download(self):
        layer = b"v" * 221
        key = digest(layer)
        final = self.root / key[7:]
        part = final.with_suffix(".part")

        def download(cmd):
            # Some curl versions check the Quay redirect's Content-Length too.
            limit = int(cmd[cmd.index("--max-filesize") + 1])
            if limit < 1341:
                return subprocess.CompletedProcess(cmd, 63)
            self.assertLessEqual(limit, 64 * 1024)
            part.write_bytes(response)
            return subprocess.CompletedProcess(cmd, 0)

        for response in (layer + b"x", b"z" * len(layer), layer):
            with patch("subprocess.run", side_effect=download) as run:
                if response == layer:
                    self.assertEqual(trial_image.fetch(self.root, key, len(layer)).read_bytes(), layer)
                    self.assertEqual(trial_image.fetch(self.root, key, len(layer)), final)
                else:
                    with self.assertRaisesRegex(ValueError, "大小或摘要不符"):
                        trial_image.fetch(self.root, key, len(layer))
                    self.assertFalse(final.exists())
                self.assertFalse(part.exists())
                run.assert_called_once()

    def test_manifest_and_large_blob_keep_their_download_limits(self):
        for size, expected in ((None, 2 << 20), (5817993838, 5817993838)):
            with self.subTest(size=size), patch("trial_image.transfer", side_effect=OSError) as transfer:
                with self.assertRaises(OSError):
                    trial_image.fetch(self.root, self.key, size)
                cmd = transfer.call_args.args[0]
                self.assertEqual(cmd[cmd.index("--max-filesize") + 1], str(expected))

    def test_broken_stream_resumes_at_last_written_byte(self):
        offsets = []

        def transfer(cmd):
            self.assertEqual(cmd[-1], trial_image.ROOT + "/blobs/" + self.key)
            self.assertEqual(cmd[cmd.index("--proto-redir") + 1], "=https")
            self.assertEqual(Path(cmd[cmd.index("-o") + 1]), self.part)
            offset = self.part.stat().st_size if self.part.exists() else 0
            offsets.append(offset)
            self.assertEqual("-C" in cmd, offset > 0)
            if offset:
                self.assertEqual(cmd[cmd.index("-C") + 1], "-")
            with self.part.open("ab") as f:
                f.write(self.layer[offset:offset + 3])
            return subprocess.CompletedProcess(cmd, [56, 18, 0, 0][len(offsets) - 1])

        with patch("subprocess.run", side_effect=transfer), patch("trial_image.time.sleep") as wait:
            self.assertEqual(self.fetch().read_bytes(), self.layer)
        self.assertEqual(offsets, [0, 3, 6, 9])
        self.assertEqual(wait.call_count, 3)
        self.assertFalse(self.part.exists())

    def test_rejected_range_does_not_erase_existing_data(self):
        self.part.write_bytes(b"test")
        for code, error in [(33, ValueError), (22, subprocess.CalledProcessError),
                            (23, subprocess.CalledProcessError), (0, ValueError)]:
            with self.subTest(code=code), patch("subprocess.run", return_value=subprocess.CompletedProcess([], code)) as run:
                with self.assertRaises(error):
                    self.fetch()
                run.assert_called_once()
                self.assertEqual(self.part.read_bytes(), b"test")
                self.assertFalse(self.blob.exists())

    def test_failure_limit_preserves_partial_for_next_run(self):
        self.part.write_bytes(b"test")
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 56)) as run, \
                patch("trial_image.time.sleep") as wait, patch("trial_image.MAX_ATTEMPTS", 3):
            with self.assertRaisesRegex(ValueError, "尝试 3 次"):
                self.fetch()
            self.assertEqual((run.call_count, wait.call_count), (3, 2))
        self.assertEqual(self.part.read_bytes(), b"test")
        self.assertFalse(self.blob.exists())

    def test_final_stream_error_is_accepted_only_with_complete_digest(self):
        def finish(cmd):
            self.part.write_bytes(self.layer)
            return subprocess.CompletedProcess(cmd, 56)

        with patch("subprocess.run", side_effect=finish) as run:
            self.assertEqual(self.fetch().read_bytes(), self.layer)
            run.assert_called_once()

    def test_tls_exception_cannot_bypass_digest_or_custom_ca(self):
        def transfer(cmd):
            if "-k" not in cmd:
                return subprocess.CompletedProcess(cmd, 60)
            self.part.write_bytes(b"bad  layer")
            return subprocess.CompletedProcess(cmd, 0)
        with patch.dict(os.environ, UCM_CA_BUNDLE=""), patch("subprocess.run", side_effect=transfer):
            with self.assertRaisesRegex(ValueError, "摘要不符"):
                self.fetch()
            self.assertFalse(self.blob.exists())
            self.assertFalse(self.part.exists())
            os.environ["UCM_CA_BUNDLE"] = "/trusted/site.crt"
            with self.assertRaises(subprocess.CalledProcessError):
                self.fetch()

    @unittest.skipUnless(os.name == "posix", "Linux Docker host")
    def test_local_cache_does_not_trust_filenames_or_outside_links(self):
        self.blob.write_bytes(b"x" * len(self.layer))
        self.part.symlink_to(self.root / "outside")
        with patch("subprocess.run") as run, self.assertRaisesRegex(ValueError, "异常"):
            self.fetch()
        run.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "Linux Docker host")
    def test_verified_manifest_config_layers_and_mismatched_identity(self):
        for data in (self.manifest, self.config, self.layer):
            (self.root / digest(data)[7:]).write_bytes(data)
        with patch("trial_image.docker_load") as load, patch("subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "ID 不符"):
                trial_image.load_public_base(self.root, digest(b"other"), self.source)
            with self.assertRaisesRegex(ValueError, "仅适用"):
                trial_image.load_public_base(self.root, self.image, self.source.replace("quay.io", "other"))
            load.assert_not_called()
            trial_image.load_public_base(self.root, self.image, self.source)
            load.assert_called_once_with(self.root / self.image[7:], [self.blob])
            run.assert_not_called()

    def test_missing_image_and_explicit_cache_skip_daemon_pull(self):
        missing = subprocess.CalledProcessError(1, ["docker"], stderr=b"No such image")
        with patch("subprocess.check_output", side_effect=[missing, self.meta]) as inspect, \
                patch("trial_image.load_public_base") as load, patch("subprocess.run") as run:
            manual_trial.prepare_base(self.root, self.image, self.source)
            self.assertEqual(inspect.call_args.args[0][-1], self.image)
            load.assert_called_once_with(self.root, self.image, self.source)
            run.assert_not_called()

    def test_pull_timeout_falls_back_to_same_base_and_checks_imported_id(self):
        absent = subprocess.CalledProcessError(1, ["docker"], stderr=b"No such image")
        wrong = self.meta.replace(self.image.encode(), digest(b"other").encode())
        with patch("subprocess.check_output", side_effect=[absent, absent, wrong]), \
                patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["docker", "pull"], 1)), \
                patch("trial_image.load_public_base") as load:
            with self.assertRaisesRegex(ValueError, "pinned ARM64"):
                manual_trial.prepare_base(None, self.image, self.source)
            self.assertEqual(load.call_args.args[1:], (self.image, self.source))

    def test_installed_or_unreachable_docker_does_not_download(self):
        denied = subprocess.CalledProcessError(1, ["docker"], stderr=b"Permission denied")
        with patch("subprocess.check_output", side_effect=[self.meta, denied]), \
                patch("trial_image.load_public_base") as load:
            manual_trial.prepare_base(self.root, self.image, self.source)
            with self.assertRaisesRegex(ValueError, "Cannot inspect"):
                manual_trial.prepare_base(self.root, self.image, self.source)
            load.assert_not_called()
