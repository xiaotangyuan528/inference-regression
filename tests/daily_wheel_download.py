import io
import hashlib
import json
import sys
import ssl
from urllib.error import HTTPError, URLError
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tasks" / "daily"))
from download import download


class DownloadTests(unittest.TestCase):
    base = "https://example.test/releases/download/kvclient-ascend-0.1.0rc3"
    name = "uc_manager_kvclient_fake-0.1.0rc3-cp312-cp312-linux_aarch64.whl"

    def artifact(self, libraries=("libasustore.so", "libkv_client.so", "libkv_transport.so")):
        payload = io.BytesIO()
        with ZipFile(payload, "w") as archive:
            for name in libraries:
                archive.writestr("ucm/" + name, "fixture")
        wheel = payload.getvalue()
        metadata = {
            "filename": self.name, "sha256": hashlib.sha256(wheel).hexdigest(),
            "source_sha": "a" * 40, "version": "0.1.0rc3", "runtime": "ascend", "backend": "FAKE",
        }
        return wheel, metadata

    def test_handoff_preserves_wheel_checksum_and_source_identity(self):
        wheel, metadata = self.artifact()
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            with patch("download.urlopen", side_effect=[io.BytesIO(json.dumps(metadata).encode()), io.BytesIO(wheel)]):
                download(self.base, path)
            self.assertEqual((path / "dist" / self.name).read_bytes(), wheel)
            self.assertEqual((path / "ucm-commit.txt").read_text().strip(), metadata["source_sha"])
            self.assertEqual((path / "wheel.sha256").read_text().strip(), metadata["sha256"] + "  dist/" + self.name)

    def test_tls_exception_uses_independently_pinned_manifest(self):
        wheel, metadata = self.artifact()
        raw = json.dumps(metadata).encode()
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            with patch("download.urlopen", return_value=io.BytesIO(raw)) as fetch:
                with self.assertRaisesRegex(ValueError, "manifest SHA-256 mismatch"):
                    download(self.base, path, "0" * 64)
                self.assertEqual(fetch.call_count, 1)
            with patch("download.urlopen", side_effect=[io.BytesIO(raw), io.BytesIO(wheel)]):
                download(self.base, path, hashlib.sha256(raw).hexdigest())
            self.assertTrue((path / "wheel.sha256").exists())

    def test_timeout_and_short_body_retry_same_asset(self):
        wheel, metadata = self.artifact()
        manifest = json.dumps(metadata).encode()
        partial = io.BytesIO(b"truncated")
        partial.headers = {"Content-Length": str(len(wheel))}
        replies = [io.BytesIO(manifest), TimeoutError(), partial, io.BytesIO(wheel)]
        with (tempfile.TemporaryDirectory() as root, patch("download.time.sleep") as wait,
              patch("download.urlopen", side_effect=replies) as get):
            download(self.base, Path(root), lock=hashlib.sha256(manifest).hexdigest())
            self.assertEqual(wait.call_count, 2)
            self.assertEqual([c.args[0] for c in get.call_args_list[1:]], [self.base + "/" + self.name]*3)
            self.assertEqual((Path(root) / "dist" / self.name).read_bytes(), wheel)

    def test_retry_budget_and_no_partial_publication(self):
        with (tempfile.TemporaryDirectory() as root, patch("download.time.sleep") as wait,
              patch("download.urlopen", side_effect=TimeoutError) as get, self.assertRaises(TimeoutError)):
            download(self.base, Path(root))
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(get.call_count, 3)

    def test_close_http_error_body_without_changing_original_error(self):
        body = io.BytesIO(b"missing")
        error = HTTPError(self.base, 404, "missing", {}, body)
        with tempfile.TemporaryDirectory() as root, patch("download.urlopen", side_effect=error):
            with self.assertRaises(HTTPError) as raised:
                download(self.base, Path(root))
        self.assertIs(raised.exception, error)
        self.assertTrue(body.closed)

    def test_http_service_error_retries(self):
        wheel, metadata = self.artifact()
        replies = [HTTPError(self.base, 503, "temporary", {"Retry-After": "3"}, None),
                   io.BytesIO(json.dumps(metadata).encode()), io.BytesIO(wheel)]
        with (tempfile.TemporaryDirectory() as root, patch("download.time.sleep") as wait,
              patch("download.urlopen", side_effect=replies)):
            download(self.base, Path(root))
            wait.assert_called_once_with(3)

    def test_certificate_and_missing_release_are_not_retried(self):
        for exc in (URLError(ssl.SSLCertVerificationError("invalid certificate")),
                    HTTPError(self.base, 404, "missing", {}, None)):
            with (tempfile.TemporaryDirectory() as root, patch("download.time.sleep") as wait,
                  patch("download.urlopen", side_effect=exc) as get, self.assertRaises(URLError)):
                download(self.base, Path(root))
            self.assertEqual(get.call_count, 1)
            wait.assert_not_called()

    def test_rejects_simulation_wrong_sha_and_wrong_libraries(self):
        for error, expected in (
            ("runtime", "identity"), ("checksum", "SHA-256"), ("library", "native libraries"),
        ):
            with self.subTest(error=error), tempfile.TemporaryDirectory() as root:
                wheel, metadata = self.artifact(("libasustore.so",) if error == "library" else
                                                ("libasustore.so", "libkv_client.so", "libkv_transport.so"))
                if error == "runtime":
                    metadata["runtime"] = "simu"
                if error == "checksum":
                    metadata["sha256"] = "0" * 64
                replies = [io.BytesIO(json.dumps(metadata).encode()), io.BytesIO(wheel)]
                with patch("download.urlopen", side_effect=replies), self.assertRaisesRegex(ValueError, expected):
                    download(self.base, Path(root))
                self.assertFalse((Path(root) / "dist").exists())


if __name__ == "__main__":
    unittest.main()
