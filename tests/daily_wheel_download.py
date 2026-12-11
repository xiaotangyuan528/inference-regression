import io
import hashlib
import json
import sys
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
