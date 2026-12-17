"""Read-only handoff. No network, Docker daemon or elevated host access required."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/daily/download-tc02.sh"


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "Linux download entry")
class DownloadKit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        curl = self.root / "curl"
        curl.write_text("""#!/usr/bin/env bash
set -eu
printf '%s\\n' "$*" >> "$FIXTURE/requests"
url=${!#}
[[ "$url" == https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-*/tc02-a2.tar* ]] || exit 90
while [[ "$1" != --output ]]; do shift; done
[[ "$2" == "${url##*/}" ]] || exit 91
cp "$FIXTURE/$2" "$2"
""")
        curl.chmod(0o700)
        self.data = self.root / "tc02-a2.tar"
        self.data.write_bytes(b"install must never be run in download-only mode")
        self.sums = self.root / "tc02-a2.tar.sha256"
        self.sums.write_text(hashlib.sha256(self.data.read_bytes()).hexdigest() + "  tc02-a2.tar\n")

    def run_script(self, flag="--download-only", **overrides):
        env = {"PATH": str(self.root) + ":" + os.environ["PATH"], "FIXTURE": str(self.root),
               "UCM_CA_BUNDLE": "/etc/trusted-site.pem"}
        env.update(overrides)
        return subprocess.run(["bash", str(SCRIPT), flag], cwd=self.root, env=env,
                              capture_output=True, text=True, timeout=20)

    def test_download_only_does_not_install_or_overwrite(self):
        for _ in range(2):
            run = self.run_script()
            self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(len(list(self.root.glob("tc02-a2.*/tc02-a2.tar"))), 2)
        requests = (self.root / "requests").read_text().splitlines()
        self.assertEqual(len(requests), 4)
        for request in requests:
            self.assertIn("--proto =https --proto-redir =https", request)
            self.assertIn("--cacert /etc/trusted-site.pem", request)

    def test_tls_exception_keeps_integrity_check_without_fetching_untrusted_checksum(self):
        opts = dict(UCM_DAILY_INSECURE_DOWNLOADS="1")
        self.assertNotEqual(self.run_script(**opts).returncode, 0)
        self.assertFalse((self.root / "requests").exists())
        opts["UCM_INSTALL_ARCHIVE_SHA256"] = hashlib.sha256(self.data.read_bytes()).hexdigest()
        self.assertEqual(self.run_script(**opts).returncode, 0)
        request, = (self.root / "requests").read_text().splitlines()
        self.assertIn("--insecure", request)
        self.assertNotIn(".tar.sha256", request)
        self.assertNotIn("--cacert", request)
        self.data.write_bytes(b"wrong")
        self.assertNotEqual(self.run_script(**opts).returncode, 0)

    def test_rejects_corruption(self):
        self.data.write_bytes(b"wrong")
        self.assertNotEqual(self.run_script().returncode, 0)

    def test_rejects_untrusted_checksum_paths_before_fetching_archive(self):
        self.sums.write_text("a"*64 + "  ../other.tar\n")
        self.assertNotEqual(self.run_script().returncode, 0)
        self.assertEqual(len((self.root / "requests").read_text().splitlines()), 1)

    def test_unknown_option_does_not_install(self):
        self.assertEqual(self.run_script("--unknown").returncode, 64)
        self.assertFalse((self.root / "requests").exists())
