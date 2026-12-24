"""A5 DP8 smoke checks, no model download, accelerators or running Docker required."""
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import manual_trial
import assembly
import case_evidence
import case_config
import connector_adapters
import engine_adapters
import fake_store
import images
import matrix
import plans
import run_options
import toolchain

IMAGE = "sha256:" + "9" * 64


def config(**resources):
    return plans.site_config(dict(version=2, environment="a5", mode="script",
                                  images={"deepseek-v41": IMAGE}, resources=resources))


class DeepSeekA5(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.tmp = Path(root.name)
        self.model = self.tmp / "deepseek-ai" / "DeepSeek-V4___1-Flash"
        self.model.mkdir(parents=True)
        (self.model / "config.json").write_text(json.dumps(dict(
            model_type="deepseek_v41", quantization_config={"quant_method": "fp8"},
            text_config=dict(model_type="deepseek_v41_text", num_hidden_layers=40, hidden_size=5120))))
        (self.model / "part.safetensors").write_bytes(b"fixture")
        (self.model / "tokenizer.json").write_text("{}")
        self.cfg = config(exclusive=False)
        self.row = assembly.expand_case(self.cfg, "TC-01")
        self.case = self.row["profile"]

    def test_scope_and_automatic_budget_stay_independent(self):
        self.assertEqual(self.cfg["enabled_cases"], ["TC-02"])
        self.assertEqual(self.row["devices"], "0,1,2,3,4,5,6,7")
        self.assertEqual(self.row["shm_size"], "512g")
        self.assertEqual(self.row["image"], IMAGE)
        self.assertNotIn("image_recipe", self.case)
        self.assertEqual(self.row["model"], "/home/models/DeepSeek-V4.1-Flash")
        self.assertEqual([s["id"] for s in self.case["workflow"]],
                         ["download", "install", "start", "write", "restart", "readback"])
        self.assertEqual([len(self.case["acceptance"][p]) for p in ("write", "readback")], [5, 6])
        before = self.cfg["cases"]["TC-02"]
        self.assertEqual(before["image"], "minimax")
        self.assertTrue(before["profile"]["image_recipe"].startswith("06aac453"))
        self.assertNotIn("data_parallel_size", before["profile"])
        self.assertNotIn("base_image", before["profile"])
        self.assertNotIn("kv_ns_ids", before["profile"])
        self.assertEqual(self.cfg["defaults"]["shm_size"], "32g")
        self.assertEqual(self.cfg["cases"]["TC-03"]["image"], "vllm")
        for env in ("a2", "a3"):
            other = plans.site_config(dict(version=2, environment=env))["cases"]["TC-01"]
            self.assertNotIn("engine_options", other["profile"])
            self.assertEqual(other["image"], "vllm")

    def test_assembled_resources_reach_docker(self):
        env = matrix.case_environment("TC-01", self.row,
                                      {"HCCL_BUFFSIZE": "32", "UCM_DAILY_WHEEL_BASE": "https://example.org"})
        self.assertEqual(env["UCM_TEST_NPU"], self.row["devices"])
        self.assertEqual(env["UCM_SHM_SIZE"], "512g")
        self.assertEqual(env["HCCL_OP_EXPANSION_MODE"], "CCU_SCHED")
        self.assertEqual(env["HCCL_BUFFSIZE"], "1600")
        docker = (ROOT / "scripts/run-a2-docker-daily.sh").read_text()
        for key, value in self.row["launch_env"].items():
            self.assertEqual(env[key], value)
            self.assertIn(key, docker)
        self.assertEqual(config(shm_size="128g")["cases"]["TC-01"]["shm_size"], "128g")
        self.assertIn("TC-01", config(devices="0,1,2,3,4,5,6")["errors"])

    def test_manual_scope_differs_from_the_unchanged_daily_suite(self):
        site = self.tmp / "nightly.json"
        data = dict(version=2, environment="a5", mode="script", enabled_cases=["TC-01"], images={})
        manual_trial.save_trial(site, data, self.cfg["cases"]["TC-01"], self.row["model"], IMAGE)
        self.assertNotIn("enabled_cases", json.loads(site.read_text()))
        selected = run_options.Selection(cases=("TC-01",), shared=True).configure(site, site.read_bytes())
        self.assertEqual(selected["enabled_cases"], ["TC-01"])
        self.assertEqual(selected["scheduled_cases"], ["TC-02"])
        self.assertEqual(selected["images"]["deepseek-v41"], IMAGE)

    def test_checkpoint_selection(self):
        self.assertEqual(manual_trial.checkpoint(self.tmp), self.model.resolve())
        self.assertEqual(manual_trial.checkpoint(self.model), self.model.resolve())
        sibling = self.tmp / "other"
        sibling.mkdir()
        (sibling / "config.json").write_text("{}")
        (sibling / "part.safetensors").write_bytes(b"fixture")
        with self.assertRaisesRegex(ValueError, "--model"):
            manual_trial.checkpoint(self.tmp)
        with self.assertRaisesRegex(ValueError, "--model"):
            manual_trial.checkpoint(self.tmp / "absent")

    def test_topology_and_checkpoint(self):
        row = dict(self.row, model=str(self.model))
        case = case_config.resolve("TC-01", row["model"], row["devices"], profile=self.case)
        size = manual_trial.preflight.check_weights(self.model)
        self.assertGreater(size, 0)
        self.assertEqual(case["data_parallel_size"], 8)
        self.assertEqual(case["tensor_parallel_size"], 1)
        self.assertEqual(case["quantization"], "deepseek_v4_fp8")
        self.assertEqual(case["checkpoint_quantization"], "fp8")
        for changes in (dict(tensor_parallel_size=8), dict(data_parallel_size=1)):
            with self.assertRaisesRegex(ValueError, "TP"):
                case_config.resolve("TC-01", str(self.model), row["devices"], profile=dict(self.case, **changes))
        with self.assertRaisesRegex(ValueError, "NPUs"):
            case_config.resolve("TC-01", str(self.model), "0,1,2,3,4,5,6,6", profile=self.case)

    def test_unidentified_or_incompatible_quantization_stops_before_launch(self):
        for method in (None, "ascend", "int8"):
            cfg = json.loads((self.model / "config.json").read_text())
            cfg["quantization_config"]["quant_method"] = method
            (self.model / "config.json").write_text(json.dumps(cfg))
            with self.assertRaisesRegex(ValueError, "DeepSeek V4 FP8"):
                case_config.resolve("TC-01", str(self.model), self.row["devices"], profile=self.case)

    def test_options_are_typed(self):
        args = engine_adapters.engine_args(self.case)
        for opt, value in (("--data-parallel-size", "8"), ("--tensor-parallel-size", "1"),
                           ("--tokenizer-mode", "deepseek_v41"), ("--reasoning-parser", "deepseek_v41"),
                           ("--block-size", "128"), ("--max-model-len", "4096"),
                           ("--quantization", "deepseek_v4_fp8")):
            self.assertEqual(args.count(opt), 1)
            self.assertEqual(args[args.index(opt) + 1], value)
        self.assertIn("--enable-expert-parallel", args)
        self.assertIn("--no-enable-prefix-caching", args)
        self.assertNotIn("--enable-prefix-caching", args)
        self.assertNotIn("--additional-config", args)
        self.assertEqual(json.loads(args[args.index("--engram-config") + 1]),
                         dict(cpu_offload=True, dp_shared_memory=True))
        for options in ({"block_size": True}, {"extra_args": ["--trust-remote-code"]},
                        {"prefix_caching": 0}, {"tokenizer_mode": "--port"}, {"speculative_config": {}},
                        {"engram_config": {"cpu_offload": True, "dp_shared_memory": 1}}):
            with self.assertRaises(ValueError):
                engine_adapters.engine_args(dict(self.case, engine_options=options))

    def test_same_launch_argv_and_stores_checked_twice(self):
        output = self.tmp / "output"
        output.mkdir()
        case = dict(self.case, model_path="/models/daily", model_variant="default")
        profile = self.tmp / "case.json"
        profile.write_text(json.dumps(case))
        for phase in case_evidence.engine_logs(case):
            transfer = fake_store.prepare(ROOT / "tasks/daily/fake.yaml", output / "ucm.yaml",
                                          profile, str(output / "cache"))
            with patch.object(sys, "argv", ["launch_case.py", str(profile), str(output), "18081",
                                            json.dumps(transfer), phase]), patch.dict(os.environ, {}), \
                    patch.object(os, "execvp") as launch:
                runpy.run_path(str(ROOT / "tasks/daily/launch_case.py"), run_name="__main__")
                launch.assert_called_once()
                self.assertEqual(launch.call_args.args[0], "vllm")
        case_evidence.verify_engine_args(self.tmp, case)
        case_evidence.verify_store(self.tmp, case)
        argv = output / "readback-engine-argv.json"
        original = json.loads(argv.read_text())
        for opt in ("--data-parallel-size", "--tensor-parallel-size", "--engram-config", "--block-size"):
            altered = list(original)
            altered[altered.index(opt) + 1] = "999"
            argv.write_text(json.dumps(altered))
            with self.assertRaises(ValueError):
                case_evidence.verify_engine_args(self.tmp, case)
        argv.write_text(json.dumps(original + ["--enable-prefix-caching"]))
        with self.assertRaises(ValueError):
            case_evidence.verify_engine_args(self.tmp, case)
        argv.write_text(json.dumps(original))
        for phase in case_evidence.engine_logs(case):
            cfg = output / (phase + "-ucm.yaml")
            data = plans.read(cfg)
            store = data["ucm_connectors"][0]["ucm_connector_config"]
            self.assertEqual(store["kv_ns_ids"], {"fa": "100", "wa": "101"})
            old = cfg.read_bytes()
            store["kv_ns_ids"]["wa"] = "100"
            cfg.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                case_evidence.verify_store(self.tmp, case)
            cfg.write_bytes(old)

    def test_invalid_namespaces_rejected(self):
        for ids in ([100, 101], {"fa": 100, "wa": 101}, {"fa": "100", "wa": "100"}, {"wa": "100"}):
            with self.assertRaises(ValueError):
                connector_adapters.validate(dict(self.case, kv_ns_ids=ids))

    def test_mismatched_base_blocked_before_runtime_probe(self):
        base, source = images.pinned_spec(self.case["base_image"])
        self.assertIn("@sha256:", source)
        pins = toolchain.read()
        labels = {"kvclient.daily.node": pins["node"], "kvclient.daily.dsh": pins["dsh"]}
        with patch.object(images, "image_metadata", return_value=dict(Config=dict(Labels=labels))), \
                patch.object(images, "dependencies") as probe:
            with self.assertRaisesRegex(ValueError, "ID"):
                images.Catalog().prepare(IMAGE, None, self.case, None)
            probe.assert_not_called()
            labels["kvclient.daily.base"] = base
            images.Catalog().prepare(IMAGE, None, self.case, None)
            probe.assert_called_once()


if __name__ == "__main__":
    unittest.main()
