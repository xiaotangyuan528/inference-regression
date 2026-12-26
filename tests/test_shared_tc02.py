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
import ascend_devices
from case_config import engine_args


class SharedTC02(unittest.TestCase):
    def setUp(self):
        self.cfg = nightly.plans.load(ROOT / "examples/nightly.json", shared=True)
        self.row = {**self.cfg["defaults"], **self.cfg["cases"]["TC-02"]}
        self.info = "".join(
            f"| {i} 910B3 | OK | 92.0 36 0 / 0 |\n| 0 | 0000:C1:00.0 | 0 0 / 0 7480 / 65536 |\n"
            f"| {i} 0 | {101+i} | aiv_bench | 3518 | NA |\n| {i} 0 | {201+i} | aiv_bench | 626 | NA |\n"
            for i in range(8))

    def test_950_separate_name_no_chip_column_and_one_busy_device(self):
        # npu-smi 25.6.0. The second row has no chip ID and the bus itself reads NA.
        info = "".join(
            f"| {i} | Ascend950PR | OK | 251.2 44 0 / 0 |\n"
            f"|   |             | NA | 0 0 / 0 {used} / 131072 |\n"
            for i, used in enumerate((5291, 5272, 5277, 5273, 5293, 5275, 5580, 5287)))
        info += "| NPU ID | Process id | Process name | Process memory(MB) | Process id in container |\n"
        info += "".join(f"| No running processes found in NPU {i} |\n" for i in range(8) if i != 6)
        busy = "| 6 | 431 | existing_worker | 306 | NA |"
        info += busy
        site = dict(version=2, environment="a5", mode="script")
        def load(cfg):
            state = nightly.plans.site_config(cfg)
            return {**state["defaults"], **state["cases"]["TC-02"]}
        shared = load(nightly.plans.shared_trial(site))
        exclusive = load(site)
        with self.assertRaisesRegex(ValueError, "^NPU 6 有 1 个进程"):
            preflight.device_snapshot(info, exclusive)
        data = preflight.device_snapshot(info, shared)
        self.assertEqual(data["cardModels"], dict.fromkeys(map(str, range(8)), "Ascend950PR"))
        self.assertEqual(data["freeHBMmb"]["6"], 125492)
        self.assertEqual(data["devicePids"]["6"], [431])
        self.assertEqual(data["devicePids"]["0"], [])
        self.assertTrue(preflight.device_snapshot(
            info.replace(busy, "| No running processes found in NPU 6 |"), exclusive)["exclusive"])
        for invalid in (info.replace("OK", "Fault", 1), info.replace("5580", "23000"),
                        info.replace(busy, ""), info.replace(busy, busy + "\n| No running processes found in NPU 6 |"),
                        info.replace("950PR", "950DT", 1)):
            with self.subTest(sample=invalid[:70]), self.assertRaises(ValueError):
                preflight.device_snapshot(invalid, shared)

    def test_950_trial_fraction_matches_engine_and_preflight_on_a_busy_host(self):
        import tc02_site
        with patch.dict(os.environ, {"UCM_INSTALL_ENVIRONMENT": "a5", "UCM_INSTALL_MODE": "script"}):
            default = tc02_site.site_template()
            trial = tc02_site.site_template("--shared", "0.50")
            self.assertEqual(default["resources"], {"exclusive": False})
            self.assertFalse(trial["resources"]["exclusive"])
            self.assertTrue(tc02_site.site_template("--exclusive")["resources"]["exclusive"])
            for args in ((None, "0.5"), ("--shared", "nan"), ("--shared", "0.0"),
                         ("--shared", "1.0"), ("--shared", "-0.5"), ("--wrong", None)):
                with self.assertRaises(ValueError):
                    tc02_site.site_template(*args)
        def selected(site):
            config = nightly.plans.site_config(nightly.plans.shared_trial(site))
            return {**config["defaults"], **config["cases"]["TC-02"]}
        info = "".join(
            f"| {i} | Ascend950PR | OK | 251 44 0 / 0 |\n"
            f"|   |             | NA | 0 0 / 0 {131072-free} / 131072 |\n"
            f"| {i} | {123+i} | other | 48000 | NA |\n"
            for i, free in enumerate((76937,76956,76953,76957,76937,76955,76658,76940)))
        with self.assertRaisesRegex(ValueError, "111412 MB"):
            preflight.device_snapshot(info, selected(default))
        row = selected(trial)
        self.assertEqual(preflight.device_snapshot(info, row)["freeHBMmb"]["6"], 76658)
        self.assertEqual(engine_args(row["profile"])[-2:], ["--gpu-memory-utilization", "0.5"])
        with self.assertRaisesRegex(ValueError, "65536 MB"):
            preflight.device_snapshot(info.replace("54414 /", "65537 /", 1), row)

    def test_new_site_shares_but_explicit_exclusivity_is_enforced(self):
        self.assertEqual(self.cfg["enabled_cases"], ["TC-02"])
        with self.assertRaises(ValueError):
            preflight.cards(self.info, ["0"], 50000)
        data = preflight.device_snapshot(self.info, self.row)
        self.assertEqual(data["freeHBMmb"], dict.fromkeys(map(str, range(8)), 58056))
        self.assertEqual(data["devicePids"]["7"], [108, 208])
        self.assertEqual(engine_args(self.row["profile"])[-2:], ["--gpu-memory-utilization", "0.85"])
        template = nightly.plans.load(ROOT / "examples/nightly.json")
        self.assertFalse(template["defaults"]["exclusive"])
        self.assertEqual(template["cases"]["TC-02"], self.cfg["cases"]["TC-02"])
        default = nightly.plans.site_config(dict(version=2, mode="script", resources={"exclusive": True}))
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

    def test_shared_release_is_not_a_second_admission_check(self):
        from ascend_devices import valid_observations
        baseline = preflight.device_snapshot(self.info, self.row)
        busy = self.info.replace("7480", "28700")
        with patch.object(subprocess, "check_output", side_effect=["", busy]):
            release = preflight.release_state("a"*36, self.row, baseline)
        self.assertEqual(release["status"], "observed")
        with self.assertRaisesRegex(ValueError, "剩余"):
            preflight.device_snapshot(busy, self.row)
        args = (self.row["devices"].split(","), self.row["profile"]["npu_policy"])
        self.assertTrue(valid_observations(baseline, release, *args))
        for field, value in (("devicePids", [101, 333]), ("devicePids", [True]), ("devicePids", [101, 101]),
                             ("devicePids", "101"), ("cardModels", "910B4"), ("totalHBMmb", 40000),
                             ("freeHBMmb", -1), ("freeHBMmb", True)):
            wrong = dict(release, **{field: {**release[field], "0": value}})
            self.assertFalse(valid_observations(baseline, wrong, *args))
        for key in ("exclusive", "devicePids", "freeHBMmb", "cardModels", "totalHBMmb"):
            missing = dict(baseline)
            del missing[key]
            self.assertFalse(valid_observations(missing, release, *args))
        reduced = dict(release, devicePids={**release["devicePids"], "0": [101]})
        self.assertTrue(valid_observations(baseline, reduced, *args))
        self.assertFalse(valid_observations(baseline, reduced, args[0], {"exclusive": True}))

    def test_shared_release_observes_without_stopping_other_jobs(self):
        baseline = preflight.device_snapshot(self.info, self.row)
        for after, status in [(self.info, "observed"), (self.info.replace("101", "999"), "unverified-new-processes")]:
            with patch.object(subprocess, "check_output", side_effect=["", after]*3) as calls, patch("time.sleep"):
                self.assertEqual(preflight.release_state("a"*36, self.row, baseline)["status"], status)
                for call in calls.call_args_list:
                    self.assertIn(call.args[0][:2], (["docker", "ps"], ["npu-smi", "info"]))

    def test_hbm_handoff_skips_peers_unverified_releases_and_unrelated_devices(self):
        release = dict(status="observed", containerRemoved=True, **preflight.device_snapshot(self.info, self.row))
        low = dict(release, freeHBMmb=dict.fromkeys(release["devicePids"], 10000))
        idle = dict(low, devicePids=dict.fromkeys(low["devicePids"], []))
        with patch.object(subprocess, "check_output", side_effect=AssertionError("unexpected probe")):
            for sample in ({}, low, dict(idle, status="unverified"), dict(idle, containerRemoved=False),
                           dict(release, devicePids=idle["devicePids"]), dict(idle, devicePids={"10": []})):
                self.assertIsNone(ascend_devices.wait_for_hbm(self.row, sample))
            self.assertIsNone(ascend_devices.wait_for_hbm(dict(self.row, exclusive=True), idle))

    def test_hbm_handoff_stops_on_peer_or_driver_fault_without_changing_admission(self):
        # 36,836 MB is below the engine's minimum even when the site floor is lower.
        row = dict(self.row, min_free_hbm_mb=10000)
        sample = dict(status="observed", containerRemoved=True, exclusive=False,
                      devicePids={"1": []}, totalHBMmb={"1": 65536}, freeHBMmb={"1": 36836})
        busy = self.info.replace("7480", "28700")
        with (patch.object(subprocess, "check_output", return_value=busy) as probe,
              patch("ascend_devices.time.sleep", side_effect=AssertionError("unexpected delay"))):
            receipt = ascend_devices.wait_for_hbm(row, sample)
            self.assertEqual((receipt["status"], receipt["targetMB"]), ("busy", {"1": 55706}))
            self.assertEqual(probe.call_args.args, (["npu-smi", "info"],))
            with self.assertRaisesRegex(ValueError, "剩余"):
                preflight.device_snapshot(busy, row)
            probe.return_value = busy.replace("OK", "Fault", 1)
            with self.assertRaisesRegex(ValueError, "健康异常"):
                ascend_devices.wait_for_hbm(row, sample)
            self.assertEqual(probe.call_count, 2)
