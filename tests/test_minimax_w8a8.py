"""Coverage of the selected Ascend W8A8 checkpoint from the site to both engine invocations."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import w8a8_fixture

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import nightly
import case_config
import case_evidence
import matrix
import plans
import preflight
import tc02_site
import transfer_fixture

CHECKPOINT = "MiniMax-M2.7-w8a8-QuaRot"
DEVICES = "0,1,2,3,4,5,6,7"


class W8A8(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.model = self.root / CHECKPOINT
        self.model.mkdir()
        w8a8_fixture.write_model(self.model)
        self.site = dict(version=2, mode="script", images={"minimax": "sha256:" + "a"*64},
                         models={"MiniMax-M2.7": str(self.model)})
        self.row = nightly.expand_case(plans.site_config(self.site), "TC-02")

    def test_default_directory_uses_site_model_root_but_retains_api_name(self):
        for root in ("/data/models", "/mnt/custom"):
            cfg = plans.site_config(dict(version=2, mode="script", model_root=root))
            self.assertEqual(matrix.enabled_cases(cfg), ("TC-02",))
            row = cfg["cases"]["TC-02"]
            self.assertEqual(row["model"], root + "/" + CHECKPOINT)
            self.assertEqual(row["profile"]["model"], "MiniMax-M2.7")
            self.assertEqual(row["devices"], DEVICES)
            self.assertEqual(row["variant"], "w8a8")
            self.assertEqual(row["profile"]["tensor_parallel_size"], 8)
            self.assertEqual(row["profile"]["npu_count"], 8)
            self.assertTrue(row["profile"]["layerwise"] and row["profile"]["expert_parallel"])
            self.assertEqual(row["profile"]["backend"], "FAKE")
            self.assertEqual(row["profile"]["connector"], "ucm")
            self.assertNotIn("allocation", row)
        for devices in ("0,1,2,3", "0,1,2,3,4,5,6", "0,1,2,3,4,5,6,6"):
            bad = plans.site_config(dict(self.site, resources=dict(devices=devices)))
            self.assertIn("8", bad["errors"]["TC-02"])

    def test_same_variant_flows_through_script_dsh_and_the_standalone_matrix(self):
        for mode in ("script", "dsh"):
            calls = []
            env = dict(UCM_DAILY_WHEEL_BASE="https://example.invalid", UCM_DAILY_MODEL_VARIANT="fp8",
                       UCM_DSH_API_KEY="dummy")
            def runner(name, cmd, child):
                calls.append((cmd[-1], child))
                return 0
            for row in (self.row, {k: self.row[k] for k in ("image", "model", "devices")}):
                matrix.submit({"TC-02": row}, env, runner, mode=mode)
            self.assertEqual(len(calls), 2)
            for actual, child in calls:
                self.assertEqual(actual, mode)
                self.assertEqual(child["UCM_DAILY_MODEL_VARIANT"], "w8a8")
                self.assertEqual(child["UCM_MODEL"], str(self.model))
                self.assertEqual(child["UCM_TEST_NPU"], DEVICES)
                self.assertEqual("UCM_DSH_API_KEY" in child, mode == "dsh")

    def test_checkpoint_is_checked_by_content_before_docker(self):
        case, _ = preflight.check_model(self.row, "TC-02", "model-key")
        self.assertEqual(case["model_variant"], "w8a8")
        self.assertEqual(case["quantization"], "ascend")
        self.assertRegex(case["quantization_description_sha256"], "^[0-9a-f]{64}$")
        for config in ({"num_hidden_layers": 1}, {"quantization_config": {"quant_method": "fp8"}},
                       {"model_type": "eagle3"}):
            cfg = dict(model_type="minimax_m2", num_hidden_layers=62)
            nightly.save(self.model / "config.json", dict(cfg, **config))
            with self.assertRaisesRegex(ValueError, "model-key"):
                preflight.check_model(self.row, "TC-02", "model-key")
        w8a8_fixture.metadata(self.model)
        desc = self.model / "quant_model_description.json"
        original = json.loads(desc.read_bytes())
        for change in ({"model_quant_type": "W4A8"}, {"k_cache": "C8"}, {"layer": "W8A8_MXFP8"},
                       {"optional": {"quarot": {"rotation_map": {"global_rotation": "../untrusted"}}}}):
            nightly.save(desc, dict(original, **change))
            with self.assertRaisesRegex(ValueError, "model-key"):
                preflight.check_model(self.row, "TC-02", "model-key")
        nightly.save(desc, original)
        (self.model / "optional/quarot.safetensors").unlink()
        with self.assertRaisesRegex(ValueError, "quarot.safetensors"):
            preflight.check_model(self.row, "TC-02", "model-key")
        desc.unlink()
        with self.assertRaisesRegex(ValueError, "quant_model_description"):
            preflight.check_model(self.row, "TC-02", "model-key")

    def test_reject_truncated_and_ambiguous_weights(self):
        target = self.model / "2.safetensors"
        target.write_bytes(target.read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError, target.name):
            preflight.check_model(self.row, "TC-02", "model-key")
        w8a8_fixture.write_model(self.model)
        (self.model / "model.safetensors.index.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "多套权重"):
            preflight.check_model(self.row, "TC-02", "model-key")

    def test_both_engine_invocations_require_ascend_tp8_and_experts(self):
        case, _ = preflight.check_model(self.row, "TC-02", "model-key")
        args = case_config.engine_args(case)
        self.assertEqual(args[args.index("--tensor-parallel-size")+1], "8")
        self.assertEqual(args[args.index("--quantization")+1], "ascend")
        self.assertIn("--enable-expert-parallel", args)
        self.assertFalse(any("speculative" in t or "eagle" in t for t in args))
        output = self.root / "output"
        output.mkdir()
        args += transfer_fixture.transfer_args(case, output)
        for phase in ("write", "readback"):
            nightly.save(output / (phase + "-engine-argv.json"), args)
        case_evidence.verify_engine_args(self.root, case)
        for phase in ("write", "readback"):
            log = output / (phase + "-engine-argv.json")
            for invalid in ([s.replace("ascend", "fp8") for s in args],
                            [s if s != "8" else "4" for s in args],
                            [s for s in args if s != "--enable-expert-parallel"],
                            args + ["--quantization=fp8"], args + ["--tensor-parallel-size", "8"]):
                nightly.save(log, invalid)
                with self.assertRaisesRegex(ValueError, phase):
                    case_evidence.verify_engine_args(self.root, case)
            nightly.save(log, args)

    def test_upgrade_preview_only_rebinds_the_selected_checkpoint(self):
        target = self.root / "nightly.json"
        proposed = self.root / "new.json"
        old = dict(self.site, models={"MiniMax-M2.7": "/old/fp8", "GLM-5.3": "/other"},
                   resources={"devices": DEVICES}, defaults={"port": 8140})
        nightly.save(target, old)
        before = target.read_bytes()
        with self.assertRaisesRegex(ValueError, "--model"):
            tc02_site.check_upgrade(target, str(proposed))
        self.assertFalse(proposed.exists())
        with patch.dict(os.environ, {"UCM_MODEL": "/wrong"}, clear=True):
            tc02_site.check_upgrade(target, str(proposed), str(self.model))
        self.assertEqual(target.read_bytes(), before)
        old["models"]["MiniMax-M2.7"] = str(self.model)
        self.assertEqual(json.loads(proposed.read_bytes()), old)
        self.assertEqual(plans.load(proposed)["cases"]["TC-02"]["variant"], "w8a8")


if __name__ == "__main__":
    unittest.main()
