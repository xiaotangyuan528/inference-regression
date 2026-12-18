"""Two existing jobs on each card must survive the TC-02 functional trial."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import nightly
import preflight
from case_config import engine_args


class SharedTC02(unittest.TestCase):
    def setUp(self):
        self.cfg = nightly.plans.load(ROOT / "examples/nightly.json", shared=True)
        self.row = {**self.cfg["defaults"], **self.cfg["cases"]["TC-02"]}
        self.info = "".join(
            f"| {i} 910B3 | OK | 92.0 36 0 / 0 |\n| 0 | 0000:C1:00.0 | 0 0 / 0 7480 / 65536 |\n"
            f"| {i} 0 | {101+i} | aiv_bench | 3518 | NA |\n| {i} 0 | {201+i} | aiv_bench | 626 | NA |\n"
            for i in range(8))

    def test_shared_only_when_explicit(self):
        self.assertEqual(self.cfg["enabled_cases"], ["TC-02"])
        with self.assertRaises(ValueError):
            preflight.cards(self.info, ["0"], 50000)
        data = preflight.device_snapshot(self.info, self.row)
        self.assertEqual(data["freeHBMmb"], dict.fromkeys(map(str, range(8)), 58056))
        self.assertEqual(data["devicePids"]["7"], [108, 208])
        self.assertEqual(engine_args(self.row["profile"])[-2:], ["--gpu-memory-utilization", "0.85"])
        default = nightly.plans.load(ROOT / "examples/nightly.json")
        row = default["cases"]["TC-02"]
        self.assertEqual(row["min_free_hbm_mb"], 58000)
        self.assertTrue(row["profile"]["npu_policy"]["exclusive"])
        self.assertEqual(engine_args(row["profile"]), engine_args(self.row["profile"]))
        self.assertNotIn("npu_policy", default["cases"]["TC-01"]["profile"])
        self.assertNotIn("launch_env", default["cases"]["TC-05"])
        self.assertEqual(row["launch_env"]["HCCL_BUFFSIZE"], "512")
        with self.assertRaises(ValueError):
            preflight.device_snapshot(self.info, {**default["defaults"], **row})

    def test_per_case_tuning_allows_site_overrides_but_not_environment_injection(self):
        cfg = nightly.plans.site_config(dict(version=2, mode="script", resources={
            "gpu_memory_utilization": 0.87, "min_free_hbm_mb": 59000}))
        row = cfg["cases"]["TC-02"]
        self.assertEqual(engine_args(row["profile"])[-1], "0.87")
        self.assertEqual(row["min_free_hbm_mb"], 59000)
        for tuning in ({"exclusive": False}, {"launch_env": {"PYTHONPATH": "/tmp"}},
                       {"launch_env": {"HCCL_BUFFSIZE": "5; exit"}}, {"mem_fraction_static": 0.8},
                       {"min_free_hbm_mb": True}, {"gpu_memory_utilization": 1.1}):
            with self.assertRaises(ValueError):
                nightly.npu_policy.settings("vllm_ascend", tuning, cfg["defaults"], {})

    def test_trial_budget_checks_all_cards_and_keeps_stricter_site_floor(self):
        from run_options import Selection
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "site.json"
            for site_minimum, minimum in [(50000, 58000), (60000, 60000)]:
                path.write_text(json.dumps(dict(version=2, mode="dsh",
                                                resources=dict(min_free_hbm_mb=site_minimum))))
                cfg = Selection(("TC-02",), shared=True).configure(path, path.read_bytes())
                row = {**cfg["defaults"], **cfg["cases"]["TC-02"]}
                self.assertEqual(cfg["mode"], "dsh")
                self.assertEqual(row["min_free_hbm_mb"], minimum)
                self.assertEqual(engine_args(row["profile"])[-2:], ["--gpu-memory-utilization", "0.85"])
                self.assertEqual(json.loads(path.read_text())["mode"], "dsh")
                enough = self.info.replace("7480", str(65536 - minimum))
                preflight.device_snapshot(enough, row)
                for used in (65537 - minimum, 58877):
                    with self.assertRaisesRegex(ValueError, "NPU 0 剩余"):
                        preflight.device_snapshot(self.info.replace("7480", str(used), 1), row)

    def test_compatibility_entry_uses_site_instead_of_copying_version_proxy_or_mode(self):
        script = (ROOT / "testcases/kvclient/TC-02/run-shared.sh").read_text()
        self.assertIn('daily.py run --case TC-02 --shared "$@"', script)
        for forbidden in ("rc7", "UCM_", "/data/zsx", "https_proxy", "rm -"):
            self.assertNotIn(forbidden, script)

    def test_block_unhealthy_insufficient_and_unknown(self):
        for info in [self.info.replace("OK", "Fault", 1), self.info.replace("7480", "20000", 1),
                     self.info.replace("aiv_bench |", "aiv_bench | NA |"), self.info.replace("910B3", "910A")]:
            with self.assertRaises(ValueError):
                preflight.device_snapshot(info, self.row)

    def test_shared_release_observes_without_stopping_other_jobs(self):
        baseline = preflight.device_snapshot(self.info, self.row)
        for after, status in [(self.info, "observed"), (self.info.replace("101", "999"), "unverified-new-processes")]:
            with patch.object(subprocess, "check_output", side_effect=["", after]*3) as calls, patch("time.sleep"):
                self.assertEqual(preflight.release_state("a"*36, self.row, baseline)["status"], status)
                for call in calls.call_args_list:
                    self.assertIn(call.args[0][:2], (["docker", "ps"], ["npu-smi", "info"]))
