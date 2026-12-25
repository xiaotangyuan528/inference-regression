"""Expand one deployed site without changing the default suite or running inference."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import tc02_site as site
import nightly
import run_options


class Enrollment(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.current = Path(tmp.name) / "nightly.json"
        self.proposed = self.current.with_name("proposed.json")
        self.template = ROOT / "config/a5-ucm-site.json"
        self.dual = json.loads(self.template.read_bytes())
        original = json.loads(self.template.read_bytes())
        original.pop("enabled_cases")
        self.image = original["images"].pop("deepseek-v41")
        self.model = original["models"].pop("DeepSeek-V4.1-Flash")
        self.current.write_bytes(json.dumps(original).encode())
        self.original = self.current.read_bytes()
        catalog = patch.object(site.images.Catalog, "prepare")
        self.probe = catalog.start()
        self.addCleanup(catalog.stop)
        models = patch.object(site.preflight, "check_model", side_effect=lambda row, *_: (dict(row["profile"], model_variant=row["variant"]), 1))
        self.inspect = models.start()
        self.addCleanup(models.stop)

    def add(self, name="TC-01"):
        site.add_case(self.current, self.proposed, name, self.image, self.model)

    def preview(self, path, *cases):
        env = dict(UCM_DAILY_WHEEL_CHANNEL="nightly", UCM_NOTIFY_WHEN="off",
                   UCM_AUTO_BUILD="0", UCM_RC_PUBLISH="0")
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            status = nightly.preview(path, env=env, options=run_options.Selection(cases=cases))
        result = json.loads(stream.getvalue())
        self.assertEqual((status, result["errors"]), (0, {}))
        return result

    def test_default_site_is_unchanged_and_explicit_pair_keeps_order(self):
        before = self.preview(self.current)
        self.assertEqual(before["enabledCases"], ["TC-02"])
        self.add()
        self.assertEqual(self.current.read_bytes(), self.original)
        self.assertEqual(json.loads(self.proposed.read_bytes()), self.dual)
        self.assertEqual([c.args[:2] for c in self.probe.call_args_list],
                         [(self.dual["images"]["minimax"], None), (self.image, None)])
        self.assertEqual([c.args[1] for c in self.inspect.call_args_list], ["TC-02", "TC-01"])
        after = self.preview(self.proposed)
        self.assertEqual(after["selection"]["source"], "nightly")
        self.assertEqual(after["mode"], "script")
        self.assertEqual(after["missingReleaseCases"], ["TC-05"])
        self.assertEqual(after["scheduledCases"], ["TC-02", "TC-01"])
        self.assertEqual(after["enabledCases"], after["scheduledCases"])
        self.assertEqual(before["cases"]["TC-02"], after["cases"]["TC-02"])
        for name, tp, dp, shm, transfer in (("TC-02", 8, 1, "32g", "layerwise"), ("TC-01", 1, 8, "512g", "block")):
            row = after["cases"][name]
            self.assertEqual((row["tpSize"], row["dpSize"], row["shmSize"], row["transferMode"]),
                             (tp, dp, shm, transfer))
            self.assertTrue(row["imagePinConfigured"])
            self.assertFalse(row["exclusive"])
            self.assertEqual(row["steps"], ["download", "install", "start", "write", "restart", "readback"])
            one = self.preview(self.proposed, name)
            self.assertEqual(one["enabledCases"], [name])
            self.assertEqual(one["scheduledCases"], after["scheduledCases"])
        self.assertEqual(self.preview(self.current), before)

    def test_repeated_add_keeps_existing_site_bytes_and_checks_both_images(self):
        old = json.dumps(self.dual).encode()
        self.current.write_bytes(old)
        self.add()
        self.assertEqual(self.proposed.read_bytes(), old)
        self.assertEqual(self.probe.call_count, 2)
        self.assertEqual(self.inspect.call_count, 2)

    def test_respects_assignment_and_rejects_conflicting_model_or_image(self):
        for change in (dict(assignments=[dict(strategy="script", environment="a5", cases=["TC-02"])]),
                       dict(assignments_file="/tmp/no-file"),
                       dict(images={"deepseek-v41": "sha256:"+"5"*64}),
                       dict(models={"DeepSeek-V4.1-Flash": "/other"})):
            data = json.loads(self.original)
            data.update(change)
            self.current.write_bytes(json.dumps(data).encode())
            with self.assertRaises(ValueError):
                self.add()
            self.assertFalse(self.proposed.exists())
        self.probe.assert_not_called()

    def test_explicit_plugin_enrollment_requires_its_own_images_models_and_pins(self):
        data = json.loads((ROOT / "config/trials/a5-assembly.json").read_bytes())
        original = json.dumps(dict(self.dual, artifacts=data["artifacts"])).encode()
        self.current.write_bytes(original)
        pin = data["images"]["vllm"]
        args = self.current, self.proposed, "TC-03", pin, data["models"]["GLM-5.3-Flash"]
        with patch.dict(os.environ, dict(UCM_DAILY_WHEEL_CHANNEL="nightly"), clear=True):
            with patch.object(site.images, "probe_master", side_effect=ValueError("Master unavailable")):
                with self.assertRaisesRegex(ValueError, "TC-03.*Master unavailable"):
                    site.add_case(*args)
                self.assertFalse(self.proposed.exists())
            with patch.object(site.images, "probe_master") as master:
                site.add_case(*args)
                master.assert_called_once_with(pin)
            cfg = site.plans.load(self.proposed)
            policies = site.validate_nightly_scope(cfg, os.environ)
            self.assertEqual(policies["wheel"]["source"], "nightly")
            self.assertEqual(policies["mooncake"]["version"], "0.1.0rc4")
            self.assertEqual(cfg["enabled_cases"], data["enabled_cases"])
            with patch.object(site.images, "probe_master") as master:
                site.check_upgrade(self.proposed, self.current.with_name("upgrade.json"))
                master.assert_called_once_with(pin)
        self.assertEqual(self.current.read_bytes(), original)
        self.assertEqual(self.preview(self.proposed)["artifactProvider"], "mixed")

    def test_unknown_case_and_plugin_cannot_silently_expand_wheel_site(self):
        for name in ("TC-999", "TC-03"):
            with self.assertRaises(ValueError):
                self.add(name)
            self.assertFalse(self.proposed.exists())
        self.probe.assert_not_called()

    def test_broken_second_image_or_model_produces_no_proposal(self):
        self.probe.side_effect = [None, ValueError("wrong image")]
        with self.assertRaisesRegex(ValueError, "TC-01.*deepseek-v41"):
            self.add()
        self.assertFalse(self.proposed.exists())
        self.probe.side_effect = None
        self.inspect.side_effect = [({"tensor_parallel_size": 8}, 100), site.Problems(["no model"])]
        with self.assertRaises(site.Problems):
            self.add()
        self.assertFalse(self.proposed.exists())
        self.assertEqual(self.original, self.current.read_bytes())
