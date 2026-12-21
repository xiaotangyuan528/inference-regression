"""All acquisition paths are anchored by one approved set of inputs."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import package_tc02 as kit
import nightly
import releases
from run_options import Selection


class ReleaseKit(unittest.TestCase):
    def setUp(self):
        self.source = (ROOT / "deploy/daily/manual-tc02.sh").read_bytes().replace(b"\r\n", b"\n")
        self.lock = (ROOT / "config/trial-candidates.json").read_bytes()
        self.version, self.pins = kit.trial_candidates(self.lock)
        self.tag = "tc02-a2-20261221.99"
        self.rev, self.archive = "a" * 40, "b" * 64
        self.values = (self.rev, self.archive, self.version, self.pins["wheel"], self.tag)

    def test_install_manual_and_update_are_bound_to_same_archive(self):
        launcher = kit.manual_entry(self.source, *self.values)
        installation = kit.installer((ROOT / "install.py").read_bytes(), self.rev, 100,
                                     self.archive, self.pins, tag=self.tag)
        for value in self.rev, self.archive, self.tag, self.pins["wheel"]:
            self.assertIn(value.encode(), installation)
            self.assertIn(value.encode(), launcher)
        self.assertIn(b'--version "$trial_version" --manifest-sha256 "$wheel_pin"', launcher)
        self.assertIn(b'"$kit/framework.bundle"', launcher)
        self.assertIn(b'git rev-parse HEAD', launcher)
        self.assertNotIn(b'fetch --', launcher)
        self.assertNotIn(b'http.sslVerify=false', launcher)
        self.assertEqual(set(kit.RELEASE_TAG.findall(launcher.decode())), {self.tag})
        with self.assertRaises(ValueError):
            kit.manual_entry(launcher, *self.values)
        if os.name == "posix":
            subprocess.run(["bash", "-n"], input=launcher, check=True)

    def test_no_stale_mixed_or_malformed_pins(self):
        with self.assertRaises(ValueError):
            kit.trial_candidates(self.lock, {"wheel": "7" * 64})
        for field in ("version", "manifest_sha256"):
            value = json.loads(self.lock)
            value["wheel"][field] = "bad"
            with self.assertRaises(ValueError):
                kit.trial_candidates(json.dumps(value))
        with self.assertRaises(ValueError):
            kit.manual_entry(self.source.replace(b"\nrev=\n", b"\nrev=old\n"), *self.values)
        with self.assertRaises(ValueError):
            kit.manual_entry(self.source, "nope", *self.values[1:])
        self.assertRegex(self.version, re.compile(r"^0[.]\d+[.]\d+rc\d+$"))

    @unittest.skipUnless(os.name == "posix", "POSIX deployment")
    def test_https_replay_must_also_match_supplied_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            cfg = folder / "site.json"
            cfg.write_text(json.dumps(dict(version=2, mode="script", images={"minimax": "sha256:" + "a"*64})))
            trial = Selection(("TC-02",), self.version, manifest=self.pins["wheel"])
            trial.configure(cfg, cfg.read_bytes())
            with self.assertRaises(ValueError):
                Selection(manifest=self.pins["wheel"]).configure(cfg, cfg.read_bytes())
            item = dict(version=self.version, base=releases.release_base("wheel", self.version),
                        lock="c"*64, source_sha="b"*40)
            with (patch("preflight.inspect", return_value={}), patch("releases.read", return_value=item),
                  patch("releases.stage") as stage, patch("nightly.execute") as run):
                self.assertEqual(nightly.batch(cfg, folder, {"UCM_NOTIFY_WHEN": "off"}, options=trial), 2)
            report = json.loads((folder / "summary.json").read_bytes())
            self.assertTrue(report["downloadTlsVerified"])
            self.assertEqual(report["repositories"]["wheel"]["phase"], "manifest")
            self.assertIn("--manifest-sha256", report["repositories"]["wheel"]["error"])
            stage.assert_not_called()
            run.assert_not_called()
