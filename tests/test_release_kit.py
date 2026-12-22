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

    def test_manual_defaults_use_the_installed_settings_and_profiles(self):
        from unittest.mock import patch
        targets = kit.manual_targets()
        self.assertIn("/data/models/MiniMax-M2.7-w8a8-QuaRot", targets)
        self.assertIn("/home/models/MiniMax-M2.7-w8a8-QuaRot", targets)
        original = kit.plans.read

        def alternate(path):
            if path.name == "install-defaults.json":
                return {"a2": {"manual_parent": "/data/new place", "manual_image": "new:v1"}}
            if path.name == "a2.yaml":
                return dict(original(path), model_root="/data/alternate")
            return original(path)

        with patch.object(kit.plans, "read", side_effect=alternate):
            script = kit.manual_entry(self.source, *self.values)
        self.assertIn(b"parent='/data/new place'", script)
        self.assertIn(b"base=new:v1", script)
        self.assertIn(b"/data/alternate/MiniMax-M2.7-w8a8-QuaRot", script)
        self.assertNotIn(b"660ce23a8357", script)

    def test_kit_validates_only_the_connectors_requested(self):
        self.assertEqual(kit.kit_dependencies(), {"wheel"})
        self.assertEqual(kit.kit_dependencies(["TC-05"]), {"wheel"})
        mixed = kit.kit_dependencies(["TC-04"])
        self.assertEqual(mixed, {"wheel", "mooncake"})
        rows = json.loads(self.lock)
        plugin = rows.pop("mooncake")
        for value in (rows, dict(rows, mooncake={"version": "invalid"})):
            self.assertEqual(kit.trial_candidates(json.dumps(value))[1], self.pins)
            self.assertEqual(set(self.pins), {"wheel"})
            with self.assertRaisesRegex(ValueError, "mooncake"):
                kit.trial_candidates(json.dumps(value), required=mixed)
        pins = kit.trial_candidates(self.lock, required=mixed)[1]
        self.assertEqual(pins["mooncake"], plugin["manifest_sha256"])
        with self.assertRaisesRegex(ValueError, "mooncake"):
            kit.trial_candidates(json.dumps(rows), {"mooncake": "b" * 64})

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
