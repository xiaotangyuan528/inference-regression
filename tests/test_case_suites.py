"""Acceptance tests for authoring and rolling out cases without touching shared code."""
import hashlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import nightly
import matrix
import plans
import tc02_site
import case_config
import case_probe
import criteria
import inspect_case
import launch_case
import transfer_fixture


class CaseSuites(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.root = self.work / "testcases"
        shutil.copytree(plans.CASES, self.root, ignore=shutil.ignore_patterns("TC-06"))
        self.suite = self.root / "kvclient"
        self.names = self.suite / "suite.yaml"
        self.enable("TC-02")
        self.config = self.work / "site.json"
        self.site = {"version": 2, "test_root": str(self.root), "images": {"minimax": "sha256:" + "1"*64}}
        self.config.write_text(json.dumps(self.site))
        self.extra = self.suite / "TC-06"

    def add(self):
        shutil.copytree(self.suite / "TC-02", self.extra)
        path = self.extra / "case.yaml"
        path.write_text(path.read_text().replace("TC-02", "TC-06"))

    def enable(self, *names):
        data = plans.read(self.names)
        self.names.write_text(json.dumps(dict(data, enabled_cases=names)))

    def load(self, **site):
        return plans.site_config({**self.site, **site})

    def test_default_plan_matches_actual_baseline_for_all_five(self):
        cfg = self.load()
        self.assertEqual(matrix.enabled_cases(cfg), ("TC-02",))
        self.assertEqual(matrix.kinds(cfg), {"wheel"})
        self.assertFalse(cfg["errors"])
        cases = cfg["cases"]
        reference = json.loads((ROOT / "workflows/daily-wheel.json").read_text())
        combos = [
            ("vllm_ascend", "ucm", "DeepSeek-V4.1-Flash", False),
            ("vllm_ascend", "ucm", "MiniMax-M2.7", True),
            ("vllm_ascend", "mooncake", "GLM-5.3-Flash", True),
            ("sglang", "mooncake", "DeepSeek-V4.1-Flash", False),
            ("sglang", "ucm", "GLM-5.3", True),
        ]
        self.assertTrue(set(plans.rules()["scope"]) <= set(cases))
        for i, combo in enumerate(combos, 1):
            case = cases[f"TC-0{i}"]["profile"]
            self.assertEqual((case["engine"], case["connector"], case["model"], case["layerwise"]), combo)
            self.assertEqual(case["backend"], "FAKE")
            self.assertEqual(reference, case["workflow"])
            self.assertIn("Shanghai", case["prompt"]["accepted_answers"])
            for phase in plans.PHASES:
                self.assertEqual(set(case["acceptance"][phase]), criteria.required_checks(case["id"], phase, case))
        self.assertEqual(cases["TC-05"]["profile"]["transfer_mode"], "direct_batch_write_layer_load")

    def test_add_enable_reorder_disable_delete_only_under_testcases(self):
        original = plans.fingerprint(self.config)
        self.add()
        self.assertIn("TC-06", matrix.catalog(self.load()))
        self.assertEqual(original, plans.fingerprint(self.config))
        self.assertEqual(matrix.enabled_cases(self.load()), ("TC-02",))
        self.enable("TC-06", "TC-02")
        cfg = self.load()
        self.assertNotEqual(original, plans.fingerprint(self.config))
        self.assertEqual(matrix.enabled_cases(cfg), ("TC-06", "TC-02"))
        rows = {name: nightly.expand_case(cfg, name) for name in cfg["enabled_cases"]}
        jobs = []
        def run(name, command, env):
            self.assertEqual(command[-1], "dsh")
            self.assertEqual(env["UCM_DAILY_CASE"], name)
            jobs.append(name)
            return 1 if name == "TC-06" else 0
        result = matrix.submit(rows, {"UCM_DAILY_WHEEL_BASE": "fixture"}, run)
        self.assertEqual(result, 1)
        self.assertEqual(jobs, ["TC-06", "TC-02"])
        self.enable("TC-02")
        shutil.rmtree(self.extra)
        self.assertNotIn("TC-06", matrix.catalog(self.load()))
        self.assertEqual(original, plans.fingerprint(self.config))

    def test_alternate_root_suite_and_independent_execution_order(self):
        self.add()
        other = self.root / "smoke"
        other.mkdir()
        self.enable("TC-06")
        shutil.copy(self.names, other / "suite.yaml")
        self.extra.rename(other / "TC-06")
        self.enable("TC-02")
        cfg = self.load(suites=["smoke", "kvclient"])
        self.assertEqual(matrix.enabled_cases(cfg), ("TC-06", "TC-02"))
        self.assertEqual(cfg["cases"]["TC-06"]["profile"]["suite"], "smoke")
        self.add()
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.load(suites=["smoke", "kvclient"])

    def test_reject_duplicate_unknown_empty_or_escaping_selectors(self):
        for ids in ((), ("TC-02", "TC-02"), ("TC-06",), ("../TC-01",)):
            self.enable(*ids)
            with self.assertRaises(ValueError):
                self.load()
        with self.assertRaises(ValueError):
            self.load(suites=["../kvclient"])
        with self.assertRaises(ValueError):
            self.load(environment="../config/nightly")
        with self.assertRaises(ValueError):
            self.load(enabled_cases=["TC-01"])

    def test_data_and_runtime_are_frozen_without_host_secrets(self):
        self.add()
        self.enable("TC-06")
        file = self.extra / "case.yaml"
        file.write_text(file.read_text() + "dataset: local\nruntime: {port: 19600}\nmax_answer_tokens: 100\n")
        data = self.extra / "data.json"
        source = plans.read(self.root / "common/datasets/workshop.json")
        payload = dict(source, question="Alternative?", accepted_answers=["OK"])
        data.write_text(json.dumps(payload))
        cfg = self.load(models={"MiniMax-M2.7": str(self.work)}, defaults={"port": 18200})
        row = nightly.expand_case(cfg, "TC-06")
        self.assertEqual(row["port"], 19600)
        self.assertEqual(row["model"], str(self.work))
        self.assertEqual(row["profile"]["max_answer_tokens"], 100)
        self.assertEqual(cfg["defaults"]["ready_seconds"], 2700)
        self.assertEqual(cfg["cases"]["TC-02"]["profile"]["prompt"], source)
        data.write_text("{}")
        target = self.work / "staged"
        plans.stage(target, cfg, "TC-06", row["profile"])
        case = plans.read(target / "case.json")
        self.assertEqual(case["prompt"], payload)
        self.assertNotIn("images", case)
        self.assertNotIn("devices", case)
        self.assertIn("TC-06", self.load()["errors"])

    def test_host_rejects_mutated_plan_before_docker_or_hardware(self):
        cfg = self.load()
        row = nightly.expand_case(cfg, "TC-02")
        target = self.work / "plans/TC-02"
        plans.stage(target, cfg, "TC-02", row["profile"])
        (target / "case.json").write_text("{}")
        with patch.object(nightly.preflight, "inspect") as inspect, self.assertRaisesRegex(ValueError, "changed"):
            nightly.execute("TC-02", row, [], {}, self.work, {}, False)
        inspect.assert_not_called()

    def test_unsupported_or_mismatched_rules_stop_before_selection(self):
        self.add()
        path = self.extra / "case.yaml"
        path.write_text(path.read_text().replace("external_hit", "invalid_evidence"))
        self.assertIn("TC-06", self.load()["errors"])
        with self.assertRaises(ValueError):
            self.load(test_root="../untrusted")
        self.assertIn("TC-02", self.load(models={"MiniMax-M2.7": "not-absolute"})["errors"])
        with self.assertRaises(ValueError):
            self.load(build_wait_seconds=-1)

    def test_new_case_uses_connector_capabilities_and_matching_checkpoint(self):
        self.add()
        case = self.load()["cases"]["TC-06"]["profile"]
        (self.work / "config.json").write_text(json.dumps(dict(
            model_type="minimax_m2", quantization_config={"quant_method": "fp8"})))
        row = case_config.resolve("TC-06", str(self.work), "0,1,2,3,4,5,6,7", 8, "fp8", case)
        self.assertIsNone(row["quantization"])
        self.assertEqual(case["quantization"], "ascend")
        self.assertTrue(criteria.native_layerwise(row))
        self.assertNotIn("--quantization", launch_case.engine_args(row))
        with self.assertRaises(ValueError):
            case_config.resolve("TC-06", str(self.work), "0,1", 2, "fp8", case)
        for phase in plans.PHASES:
            self.assertEqual(criteria.required_checks("TC-02", phase),
                             criteria.required_checks("TC-06", phase, row))

    def test_invalid_case_does_not_skip_other_ready_cases(self):
        self.add()
        self.enable("TC-06", "TC-02")
        path = self.extra / "case.yaml"
        path.write_text(path.read_text() + "handler: untrusted.sh\n")
        plan = dict(source="a"*40, candidates={"wheel": {"lock": "f"*64, "base": "test", "source_sha": "a"*40}},
                    repositories={"wheel": {"status": "ready"}})
        with patch.object(nightly.delivery, "resolve", return_value=plan), patch.object(
                nightly.preflight, "inspect", return_value={}) as inspect:
            env = dict(UCM_NOTIFY_WHEN="off", UCM_DSH_API_KEY="fixture", UCM_DSH_MODEL="test",
                       UCM_DSH_UPSTREAM="https://example.invalid/v1/messages")
            rc = nightly.batch(self.config, self.work, env, check=True)
        self.assertEqual(rc, 2)
        inspect.assert_called_once()
        result = plans.read(self.work / "summary.json")
        self.assertEqual(result["cases"]["TC-06"]["phase"], "configuration")
        self.assertEqual(result["cases"]["TC-02"]["status"], "ready")
        self.assertEqual(result["missingReleaseCases"], ["TC-01", "TC-05"])

    def test_case_cannot_override_adapter_floor(self):
        profile = self.load()["cases"]["TC-02"]["profile"]
        profile["acceptance"]["readback"] = ["answer_correct"]
        self.assertIn("layerwise_wait_completed", criteria.required_checks("TC-02", "readback", profile))
        self.assertIn("written_objects_read", criteria.required_checks("TC-02", "readback", profile))

    def test_preview_and_site_verify_read_the_same_activation(self):
        with patch.object(tc02_site, "validate_site"), patch("sys.stdout", new_callable=io.StringIO) as output:
            self.assertEqual(nightly.preview(self.config), 0)
            info = json.loads(output.getvalue())
            self.assertEqual(info["enabledCases"], ["TC-02"])
            self.assertEqual(info["mode"], "dsh")
            tc02_site.verify(self.config)
            self.add()
            self.enable("TC-02", "TC-06")
            tc02_site.verify(self.config)
            self.assertIn("TC-02, TC-06", output.getvalue())

    def test_mode_is_global_validated_and_in_the_deployment_fingerprint(self):
        default = self.load()
        self.assertEqual(default["mode"], "dsh")
        script = self.load(mode="script")
        self.assertEqual(script["cases"], default["cases"])
        self.assertNotEqual(plans.configuration_digest(script, b""), plans.configuration_digest(default, b""))
        for value in ("auto", "SCRIPT", None, False, [], "script "):
            with self.assertRaisesRegex(ValueError, "mode"):
                self.load(mode=value)
        self.assertEqual(self.load(resources={"card_model": "another-card"})["defaults"]["card_model"], "another-card")
        self.assertEqual(self.load(build_poll_seconds=45)["build_poll_seconds"], 45)
        with self.assertRaisesRegex(ValueError, "build_poll_seconds"):
            self.load(build_poll_seconds=0)

    def test_unsafe_and_duplicate_yaml_cannot_silently_reconfigure(self):
        for text in ("version: 2\nversion: 2\n", "inv: !!python/object/apply:print ['unexpected']",
                     "source: &src [1]\ncopy: *src\n", "schema: .nan\n", "created: 2026-01-01\n"):
            with self.assertRaises(ValueError):
                plans.read(Path("test.yaml"), text.encode())
        self.add()
        path = self.extra / "case.yaml"
        path.write_text(path.read_text() + "environment: a3\n")
        self.assertIn("TC-06", self.load()["errors"])
        path.write_text(path.read_text().replace("environment: a3", "dataset: ../workshop"))
        self.assertIn("TC-06", self.load()["errors"])

    def test_optional_metric_threshold_and_unknown_evidence(self):
        self.add()
        path = self.extra / "case.yaml"
        path.write_text(path.read_text() + "minimum_deltas:\n  readback: {custom:loaded: 8}\n")
        profile = self.load()["cases"]["TC-06"]["profile"]
        limits = profile["minimum_deltas"]["readback"]
        name = "minimum:custom:loaded"
        self.assertIn(name, criteria.required_checks("TC-06", "readback", profile))
        for current, expected in ((13, True), (12, False)):
            before = case_probe.counters("custom:loaded 5", limits)
            after = case_probe.counters("custom:loaded " + str(current), limits)
            checks, missing = {}, []
            case_probe.evaluate_minimums(limits, case_probe.difference(before, after), checks, missing)
            self.assertEqual(checks[name], expected)
            self.assertFalse(missing)
        missing = []
        case_probe.evaluate_minimums(limits, {}, {}, missing)
        self.assertEqual(missing, ["custom:loaded"])
        path.write_text(path.read_text().replace("custom:loaded: 8", "custom:loaded: 0"))
        self.assertIn("TC-06", self.load()["errors"])

    def test_npu_request_uses_only_the_allocated_devices(self):
        case = self.suite / "TC-01/case.yaml"
        case.write_text(case.read_text() + "npu_count: 2\ntensor_parallel_size: 2\n")
        cfg = self.load(resources={"devices": "6,3,1,2"})
        self.assertEqual(cfg["cases"]["TC-01"]["devices"], "6,3")
        self.assertIn("TC-02", cfg["errors"])
        cfg = self.load(resources={"devices": "1,1"})
        self.assertIn("TC-01", cfg["errors"])

    def test_scenario_without_restart_keeps_external_read_evidence(self):
        self.add()
        self.enable("TC-06")
        path = self.extra / "case.yaml"
        spec = plans.read(path)
        spec["scenario"] = "cache_same_engine"
        path.write_text(json.dumps(spec))
        profile = self.load()["cases"]["TC-06"]["profile"]
        ids = [s["id"] for s in profile["workflow"]]
        self.assertEqual(ids, ["download", "install", "start", "write", "readback"])
        self.assertIn("written_objects_read", criteria.required_checks("TC-06", "readback", profile))
        from scenarios import engine_logs
        self.assertEqual(engine_logs(profile), ("write-engine",))
        self.assertEqual(criteria.phases(profile), ("write", "readback"))
        spec["scenario"] = "cache_write"
        path.write_text(json.dumps(spec))
        self.assertIn("TC-06", self.load()["errors"])  # no silently ignored read assertion
        del spec["acceptance"]["readback"]
        path.write_text(json.dumps(spec))
        profile = self.load()["cases"]["TC-06"]["profile"]
        self.assertEqual(criteria.phases(profile), ("write",))
        self.assertEqual(profile["workflow"][-1]["reports"], ["write/test-report.json"])
        self.assertEqual(profile["npu_policy"]["gpu_memory_utilization"], 0.85)

    def test_new_case_reuses_library_from_test_directory_only(self):
        self.add()
        path = self.extra / "case.yaml"
        case = plans.read(path)
        case.update(scenario="cache_two_restarts", dataset="workshop_bank")
        path.write_text(json.dumps(case))
        self.enable("TC-02", "TC-06")
        cfg = self.load()
        old = cfg["cases"]["TC-02"]["profile"]
        new = cfg["cases"]["TC-06"]["profile"]
        self.assertEqual(cfg["cases"]["TC-02"]["image"], cfg["cases"]["TC-06"]["image"])
        self.assertEqual(criteria.phases(new), ("write", "readback", "readback_2"))
        self.assertEqual([q["id"] for q in new["prompt"]["questions"]], ["city", "seats"])
        self.assertNotIn("questions", old["prompt"])
        self.assertNotIn("TC-06", plans.read(plans.POLICY)["wheel_required"])

    def test_short_scenario_does_not_weaken_release_evidence(self):
        import promotion
        import case_evidence
        for steps in (["start", "write"], ["start", "write", "readback"]):
            plan = {**self.load()["cases"]["TC-02"]["profile"], "workflow": plans.workflow(steps)}
            folder = self.work / "plans" / "TC-02"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "case.json").write_text(json.dumps(plan))
            with self.assertRaisesRegex(ValueError, "restart"):
                promotion.verify_wheel_case(self.work, "TC-02", {}, {})
            output = self.work / "output"
            output.mkdir(exist_ok=True)
            args = case_config.engine_args(plan) + transfer_fixture.transfer_args(plan, output)
            (output / "write-engine-argv.json").write_text(json.dumps(args))
            case_evidence.verify_engine_args(self.work, plan)
            with self.assertRaises(OSError):
                case_evidence.verify_engine_args(self.work, self.load()["cases"]["TC-02"]["profile"])

    def test_unsafe_scenarios_never_reach_the_controller(self):
        for spec in ({"start": ["write"], "write": ["start"]},
                     {"write": [], "start": []}, {"start": [], "write": ["absent"]},
                     ["start", "write", "restart"], ["start", "write", "health_after_restart", "readback"],
                     ["start", "write", "write"], ["start", "shell"]):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                plans.workflow(spec)

    def test_multi_site_discovers_all_enabled_cases_and_checks_before_install(self):
        self.add()
        self.enable("TC-02", "TC-06")
        self.config.write_text(json.dumps(dict(self.site, mode="script")))
        raw = self.config.read_bytes()
        with patch.object(tc02_site, "check_outputs"), patch.object(tc02_site.preflight, "inspect") as check:
            tc02_site.site_inputs(self.config)
            self.assertEqual([c.args[1] for c in check.call_args_list], ["TC-02", "TC-06"])
            self.assertIs(check.call_args_list[0].args[-1], check.call_args_list[1].args[-1])
            self.assertEqual(self.config.read_bytes(), raw)
            check.reset_mock()
            (self.extra / "case.yaml").write_text("id: broken")
            with self.assertRaisesRegex(ValueError, "TC-06"):
                tc02_site.site_inputs(self.config)
            check.assert_called_once()

    def test_manual_entry_does_not_preempt_batch_isolation(self):
        self.add()
        self.enable("TC-06", "TC-02")
        (self.extra / "case.yaml").write_text("id: invalid")
        with patch.object(tc02_site, "validate_site") as validate:
            tc02_site.verify(self.config, "manual")
            validate.assert_called_once()
            self.assertIn("TC-06", self.load()["errors"])
            self.assertIn("TC-02", self.load()["cases"])

    def test_only_registered_ordered_steps_reach_dsh(self):
        graph = plans.workflow(["start", "health", "write", "restart", "health_after_restart", "readback"])
        self.assertEqual(graph[2]["needs"], ["install"])
        self.assertEqual(graph[4]["needs"], ["health"])
        self.assertEqual(graph[-1]["needs"], ["health_after_restart"])
        for steps in (["write", "restart", "readback"], ["write", "start", "restart", "readback"],
                      ["start", "write", "restart", "readback", "shell"], [*plans.REQUIRED_STEPS, "write"]):
            with self.assertRaises(ValueError):
                plans.workflow(steps)

    def test_local_verifier_is_pinned_additive_and_runs_without_credentials(self):
        self.add()
        file = self.extra / "case.yaml"
        file.write_text(file.read_text() + "verifier: verify.py\n")
        script = self.extra / "verify.py"
        script.write_text("import json, os, sys\np=json.load(sys.stdin)\n"
                          "print(json.dumps(p['case_id']=='TC-06' and 'UCM_DSH_API_KEY' not in os.environ))")
        cfg = self.load()
        profile = cfg["cases"]["TC-06"]["profile"]
        self.assertEqual(profile["workflow"][-1]["id"], "verify")
        plan = self.work / "frozen"
        plans.stage(plan, cfg, "TC-06", profile)
        for phase in plans.PHASES:
            (self.work / phase).mkdir()
            for key in ("request", "response-1", "io", "observations", "test-report"):
                (self.work / phase / (key + ".json")).write_text("{}")
        with patch.dict("os.environ", UCM_DSH_API_KEY="local-fixture"):
            self.assertEqual(inspect_case.verify(plan / "case.json", self.work), 0)
        report = plans.read(self.work / "verify/test-report.json")
        self.assertTrue(criteria.valid_report(report, "TC-06", "verify", profile))
        script.write_text("print('false')")
        with self.assertRaisesRegex(ValueError, "changed"):
            plans.stage(self.work / "changed", cfg, "TC-06", profile)
        for contents, value in (("print('false')", 1), ("print('1')", None),
                                ("print('true')\nexit(2)", None)):
            (plan / "verify.py").write_text(contents)
            with self.assertRaisesRegex(ValueError, "digest"):
                inspect_case.verify(plan / "case.json", self.work)
            profile["verifier_sha256"] = hashlib.sha256((plan / "verify.py").read_bytes()).hexdigest()
            (plan / "case.json").write_text(json.dumps(profile))
            if value is not None:
                self.assertEqual(inspect_case.verify(plan / "case.json", self.work), value)
            else:
                with self.assertRaises(ValueError):
                    inspect_case.verify(plan / "case.json", self.work)
