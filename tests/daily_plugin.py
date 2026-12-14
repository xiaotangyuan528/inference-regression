import hashlib
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tasks/daily"))
import download
import plugin
import dispatch


class PluginTests(unittest.TestCase):
    base = "https://github.com/test/Mooncake/releases/download/kvclient-mooncake-0.1.0rc1"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def get(self, extra=None, digest=None, sdk="a", mc="b"):
        f = io.BytesIO()
        with tarfile.open(fileobj=f, mode="w:gz") as archive:
            for name in sorted(plugin.MEMBERS) + ([extra] if extra else []):
                data = b"\x7fELF\x02\x01" + bytes(10) + b"\x03\x00\xb7\x00" + bytes(80)
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        payload = f.getvalue()
        manifest = dict(version="0.1.0rc1", filename="kvclient-mooncake-0.1.0rc1-linux-aarch64.tar.gz",
                        runtime="ascend", platform="linux_aarch64", backend="FAKE", source_sha="a"*40,
                        mooncake_sha="b"*40, sha256=digest or hashlib.sha256(payload).hexdigest())
        responses = [io.BytesIO(json.dumps(manifest).encode()), io.BytesIO(payload)]
        with patch("download.urlopen", side_effect=responses) as request:
            download.download(self.base, self.root, plugin=True, expected_source=sdk*40, expected_mc=mc*40)
            self.assertTrue(request.call_args_list[0].args[0].endswith("/mooncake-result.json"))
        plugin.install(self.root)

    def test_install_and_tampering(self):
        self.get()
        path = plugin.verify(self.root)
        self.assertEqual(path, self.root / "runtime/plugin" / plugin.PLUGIN)
        self.assertFalse((self.root / "wheel.sha256").exists())
        path.write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "file mismatch"):
            plugin.verify(self.root)

    def test_mismatched_sources(self):
        for args in (dict(sdk="c"), dict(mc="d"), dict(digest="0"*64)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.get(**args)
            self.assertFalse((self.root / "dist").exists())

    def test_independent_handoffs(self):
        moon = dispatch.load_profile("mooncake")
        wheel = dispatch.load_profile("ucm")
        self.assertEqual(moon["tasks"]["install"]["handler"], "install-plugin.sh")
        self.assertEqual(moon["artifacts"]["checksum"], "mooncake.sha256")
        self.assertIn("plugin", moon["tasks"]["download"]["outputs"])
        self.assertIn("plugin", moon["tasks"]["install"]["inputs"])
        self.assertNotIn("wheel", moon["artifacts"])
        self.assertEqual(wheel["tasks"]["install"]["handler"], "install.sh")
        self.assertIn("wheel", wheel["tasks"]["install"]["inputs"])

    def test_unsafe_path(self):
        with self.assertRaisesRegex(ValueError, "Invalid plugin archive"):
            self.get(extra="../escape")
        self.assertFalse((self.root / "runtime/plugin").exists())

    def test_duplicate_file(self):
        with self.assertRaisesRegex(ValueError, "Invalid plugin archive"):
            self.get(extra=plugin.PLUGIN)


if __name__ == "__main__":
    unittest.main()
