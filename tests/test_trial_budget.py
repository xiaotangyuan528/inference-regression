"""A manual A5 trial gets one HBM budget, even with live peers and uneven free memory."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import trial_budget
import tc02_site
import tc02_acceptance
import promotion
from case_config import engine_args
import transfer_fixture


def host(free, total=131072):
    return "".join(
        f"| {i} | Ascend950PR | OK | 251 44 0 / 0 |\n"
        f"|   |             | NA | 0 0 / 0 {total-value} / {total} |\n"
        f"| {i} | {300+i} | other | 48000 | NA |\n"
        for i, value in enumerate(free))


def launch(site):
    _, cfg, case = tc02_site.bootstrap_case(site)
    return {**cfg["defaults"], **case}


class TrialBudget(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"UCM_INSTALL_ENVIRONMENT": "a5", "UCM_INSTALL_MODE": "script"})
        env.start()
        self.addCleanup(env.stop)
        self.row = launch(tc02_site.site_template())
        self.free = [76937, 76956, 76953, 76957, 76937, 76955, 76658, 76940]
        self.info = host(self.free)

    def test_installed_a5_service_recalculates_each_batch_without_editing_case(self):
        policy = {"UCM_SHARED_HBM_RESERVE_GIB": "8"}
        original = json.dumps(self.row)
        row = self.row.copy()
        with patch.object(trial_budget.subprocess, "check_output", side_effect=[self.info, host([100000]*8)]):
            first = trial_budget.apply(row, policy)
            second = trial_budget.apply(self.row.copy(), policy)
        self.assertEqual(json.dumps(self.row), original)
        self.assertEqual(first["budgetMiB"], 67584)
        self.assertEqual(row["min_free_hbm_mb"], 75776)
        self.assertEqual(row["gpu_memory_utilization"], 0.515625)
        self.assertEqual(engine_args(row["profile"])[-2:], ["--gpu-memory-utilization", "0.515625"])
        self.assertGreater(second["budgetMiB"], first["budgetMiB"])
        with self.assertRaisesRegex(ValueError, "75776"):
            trial_budget.ascend_devices.device_snapshot(host([75775]*8), row)

    def test_optional_shared_cap_never_changes_exclusive_or_another_engine(self):
        env = {"UCM_SHARED_HBM_RESERVE_GIB": "8"}
        with patch.object(trial_budget.subprocess, "check_output") as npu:
            self.assertIsNone(trial_budget.apply(self.row, {}))
            self.assertIsNone(trial_budget.apply(dict(self.row, exclusive=True), env))
            self.assertIsNone(trial_budget.apply(dict(self.row, profile={"engine": "sglang"}), env))
            with self.assertRaisesRegex(ValueError, "UCM_SHARED_HBM"):
                trial_budget.apply(self.row, {"UCM_SHARED_HBM_RESERVE_GIB": "0"})
            npu.assert_not_called()
            npu.side_effect = OSError()
            with self.assertRaisesRegex(ValueError, "npu-smi"):
                trial_budget.apply(self.row, env)

    def test_lowest_free_card_and_both_launches_use_one_frozen_budget(self):
        result = trial_budget.choose(self.info, self.row, 8)
        self.assertEqual(result["limitingDevice"], "6")
        self.assertEqual((result["budgetMiB"], result["minFreeMiB"]), (67584, 75776))
        self.assertEqual(result["utilization"], 0.515625)
        site = tc02_site.site_template("--shared", str(result["utilization"]), str(result["minFreeMiB"]))
        row = launch(site)
        self.assertEqual(engine_args(row["profile"])[-2:], ["--gpu-memory-utilization", "0.515625"])
        check = trial_budget.ascend_devices.device_snapshot
        self.assertEqual(check(self.info, row)["devicePids"]["6"], [306])
        self.assertEqual(check(host([75776]*8), row)["freeHBMmb"]["6"], 75776)
        with self.assertRaisesRegex(ValueError, "NPU 3 剩余 75775"):
            check(host([80000]*3 + [75775] + [80000]*4), row)

    def test_a5_uses_the_native_unfused_option_on_both_starts_only(self):
        from case_evidence import verify_engine_args, engine_logs
        profile = self.row["profile"]
        args = engine_args(profile)
        self.assertEqual(args.count("--additional-config"), 1)
        self.assertFalse(profile["expert_parallel"])
        self.assertNotIn("--enable-expert-parallel", args)
        self.assertEqual(args[args.index("--tensor-parallel-size") + 1], "8")
        self.assertEqual(json.loads(args[args.index("--additional-config") + 1]),
                         {"ascend_fusion_config": {"fusion_ops_gmmswigluquant": False}})
        for environment in ("a2", "a3"):
            with self.subTest(environment=environment):
                row = launch(dict(version=2, mode="script", environment=environment))
                self.assertNotIn("--additional-config", engine_args(row["profile"]))
                self.assertIn("--enable-expert-parallel", engine_args(row["profile"]))
                self.assertNotIn("engine_options", row["profile"])
        for invalid in ({"unknown": False}, {"fusion_ops_gmmswigluquant": "false"}, None):
            with self.assertRaises(ValueError):
                engine_args(dict(profile, engine_options=invalid))
        with self.assertRaises(ValueError):
            engine_args(dict(profile, engine="sglang"))
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run / "output").mkdir()
            args += transfer_fixture.transfer_args(profile, run / "output")
            paths = [run / "output" / (log + "-argv.json") for log in engine_logs(profile)]
            self.assertEqual(len(paths), 2)
            for path in paths:
                path.write_text(json.dumps(args))
            verify_engine_args(run, profile)
            for path in paths:
                for flag in ("--enable-expert-parallel", "--enable-expert-parallel=true", "-ep"):
                    path.write_text(json.dumps(args + [flag]))
                    with self.assertRaisesRegex(ValueError, "专家并行"):
                        verify_engine_args(run, profile)
                path.write_text(json.dumps([x for x in args if x != "--additional-config"]))
                with self.assertRaisesRegex(ValueError, "引擎配置"):
                    verify_engine_args(run, profile)
                path.write_text(json.dumps(args))

    def test_headroom_and_maximum_never_exceed_the_observed_capacity(self):
        result = trial_budget.choose(host([125492]*8), self.row, 8)
        self.assertEqual(result["utilization"], 0.85)
        self.assertEqual(result["minFreeMiB"], 111412 + 8192)
        self.assertEqual(trial_budget.choose(self.info, self.row, 12)["budgetMiB"], 62*1024)
        result = trial_budget.choose(host([76658]*8, 131071), self.row, 8)
        self.assertLessEqual(result["utilization"] * 131071, 66*1024)
        self.assertLessEqual(result["minFreeMiB"], 76658)

    def test_missing_or_bad_device_status_excessive_reserve_and_wrong_policy_block(self):
        for bad in (host(self.free[:7]), self.info.replace("OK", "Alarm", 1),
                    self.info.replace("131072", "132000", 1), self.info.replace("950PR", "910B", 1),
                    self.info.replace("300 |", "oops |", 1)):
            with self.subTest(sample=bad[:88]), self.assertRaises(ValueError):
                trial_budget.choose(bad, self.row, 8)
        for reserve in (0, -1, 1.5, True, 60):
            with self.subTest(reserve=reserve), self.assertRaises(ValueError):
                trial_budget.choose(self.info, self.row, reserve)
        with self.assertRaises(ValueError):
            trial_budget.choose(self.info, launch(tc02_site.site_template("--exclusive")), 8)
        for args in (("--exclusive", "0.5", "75000"), ("--shared", None, "75000"),
                     ("--shared", "0.5", "1000"), ("--shared", "0.5", "77GB")):
            with self.assertRaises(ValueError):
                tc02_site.site_template(*args)

    def test_shared_daily_success_is_not_formal_acceptance_or_rc(self):
        site = ROOT / "config/a2-site.json"
        report = {"status": "passed", "caseStatus": "passed", "exclusive": False,
                  "trial": False, "mode": "script", "downloadTlsVerified": True}
        self.assertEqual(promotion.exclusion(report, tc02_site.plans.rules()), "shared-npu")
        with patch.object(tc02_acceptance, "history", return_value=[(1, Path("batch.abc"), report)]):
            result = tc02_acceptance.check(Path("."), site)
        self.assertEqual((result["status"], result["reason"]), ("incomplete", "shared-npu"))

    def test_first_install_only_site_defaults_preserve_existing_or_explicit_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i, settings in enumerate(({}, {"exclusive": True}, {"exclusive": False})):
                source, dest = root / f"input{i}", root / f"site{i}"
                source.write_text(json.dumps(dict(version=2, mode="dsh", resources=settings)))
                original = source.read_bytes()
                tc02_site.seed_site(source, dest)
                self.assertEqual(source.read_bytes(), original)
                seeded = json.loads(dest.read_text())
                self.assertEqual(seeded["resources"]["exclusive"], settings.get("exclusive", False))
                self.assertEqual(seeded["mode"], "dsh")
                self.assertEqual(tc02_site.plans.load(source)["defaults"]["exclusive"],
                                 settings.get("exclusive", True))
                with self.assertRaises(FileExistsError):
                    tc02_site.seed_site(source, dest)
            source.write_text(json.dumps(dict(version=2, mode="script", resources=None)))
            with self.assertRaises(ValueError):
                tc02_site.new_site(source)


if __name__ == "__main__":
    unittest.main()
