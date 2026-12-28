"""Replay frozen evidence without a model, a container runtime or a gateway."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts/daily"), str(ROOT / "tasks/daily")]
import cache_evidence
import case_evidence
import case_probe
import connector_adapters
import criteria
import engine_adapters
import fake_store
import plans
import reference_data
import report_checks
import transfer_fixture


class TransferReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {}
        for env in ("a2", "a5"):
            for row in plans.site_config(dict(version=2, environment=env))["cases"].values():
                case = row["profile"]
                cls.cases[connector_adapters.contract(case).collector] = dict(
                    case, tensor_parallel_size=case.get("tensor_parallel_size", 8), model_path="/models/daily")

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.run = Path(work.name) / "run"
        self.output = self.run / "output"
        self.output.mkdir(parents=True)

    def test_all_collectors_reject_other_transports_on_start_and_restart(self):
        self.assertEqual(set(self.cases), {"ranges", "layer", "hicache", "direct_prefetch", "direct",
                                          "block", "native_layers"})
        for name, case in self.cases.items():
            for phase in ("write-engine", "readback-engine"):
                with self.subTest(name=name, phase=phase):
                    target = self.output / (f"{phase}-ucm.yaml" if "kv_ns_ids" in case else "ucm.yaml")
                    launch = engine_adapters.ENGINES[case["engine"]].command
                    args = launch(case, self.output, [], fake_store.transfer_config(target), {})
                    case_evidence.verify_transfer(args, case, phase, self.output)
                    for other, alternative in self.cases.items():
                        if other != name:
                            wrong = transfer_fixture.transfer_args(alternative, self.output, phase)
                            with self.assertRaises(ValueError, msg=other):
                                case_evidence.verify_transfer(wrong, case, phase, self.output)
                    flag = transfer_fixture.transfer_args(case, self.output, phase)[0]
                    for bad in ([], args + [flag], args + [flag + "=false"], args + ["--hicache-other"],
                                args + [flag[:2] + flag[2:].replace("-", "_")]):
                        with self.assertRaises(ValueError):
                            case_evidence.verify_transfer(bad, case, phase, self.output)

    def test_unplanned_parallelism_cannot_change_the_layout_between_starts(self):
        for name in ("native_layers", "direct", "direct_prefetch", "block"):
            case = self.cases[name]
            stages = {}
            for phase in ("write-engine", "readback-engine"):
                target = self.output / (f"{phase}-ucm.yaml" if "kv_ns_ids" in case else "ucm.yaml")
                launch = engine_adapters.ENGINES[case["engine"]].command
                args = launch(case, self.output, [], fake_store.transfer_config(target), {})
                path = self.output / (phase + "-argv.json")
                path.write_text(json.dumps(args))
                stages[path] = args
            case_evidence.verify_engine_args(self.run, case)
            for path, args in stages.items():
                for extra in (["--data-parallel-size", "2"], ["--dp-size=2"], ["--data_parallel_size", "2"],
                              ["-tp", "2"], ["-dp2"], ["--tp", "2"], ["--ep-size", "4"],
                              ["--no-enable-expert-parallel"]):
                    with self.subTest(name=name, path=path.name, extra=extra):
                        path.write_text(json.dumps(args + extra))
                        with self.assertRaises(ValueError):
                            case_evidence.verify_engine_args(self.run, case)
                path.write_text(json.dumps(args))

    def test_duplicate_nested_keys_and_numeric_booleans_are_not_equivalent(self):
        for name, key, replacement in (("direct_prefetch", '"load_mode": "prefetch"',
                                       '"load_mode": "wrong", "load_mode": "prefetch"'),
                                      ("ranges", '"load_async": false', '"load_async": true, "load_async": false'),
                                      ("ranges", '"use_layerwise": true', '"use_layerwise": 1'),
                                      ("ranges", '"load_async": false', '"load_async": 0')):
            case = self.cases[name]
            args = transfer_fixture.transfer_args(case, self.output)
            self.assertIn(key, args[-1])
            args[-1] = args[-1].replace(key, replacement)
            with self.subTest(name=name, key=key), self.assertRaises(ValueError):
                case_evidence.verify_transfer(args, case, "write-engine", self.output)

    def samples(self, case, value=3):
        name, prompt = case["id"], case["prompt"]
        for phase in ("write", "readback"):
            folder = self.output / phase
            folder.mkdir(exist_ok=True)
            checks = dict.fromkeys(criteria.required_checks(name, phase, case), True)
            report = dict(case_id=name, stepId=phase, writeStep="write", checks=checks,
                          checked=len(checks), passed=len(checks), failed=0)
            response = {"choices": [{"message": {"content": prompt["accepted_answers"][0]}}]}
            (folder / "test-report.json").write_text(json.dumps(report))
            (folder / "request.json").write_text(json.dumps(reference_data.payload(case, prompt)))
            (folder / "response-1.json").write_text(json.dumps(response))
            transfer_fixture.snapshots(folder, case, phase, checks, value)

    def verify(self, case):
        report_checks.verify_assertions(self.output, case["id"], case)

    def test_host_finalizer_reconciles_the_frozen_plan_runtime_and_physical_cards(self):
        session = self.run.parent
        case = dict(self.cases["direct"], visible_devices=list("01234567"), npu_selection="explicit", npu_count=8)
        self.samples(case)
        plan = session / "plan.json"
        frozen = plans.definition(case["id"])
        self.assertNotIn("tensor_parallel_size", frozen)
        plan.write_text(json.dumps(frozen))
        (session / "run-id").write_text(self.run.name)
        (session / "mode").write_text("script")
        steps = {step["id"]: {"state": "succeeded"} for step in case["workflow"]}
        receipt = dict(runId=self.run.name, status="passed", exitCode=0, steps=steps, cleanup={"status": "clean"})
        (self.run / "result.json").write_text(json.dumps(receipt))
        for expected, cards, changes in ((0, "0,1,2,3,4,5,6,7", {}),
                                         (0, "8,9,10,11,12,13,14,15", {}),
                                         (2, "0,1,2,3,4,5,6,6", {}),
                                         (2, "0,1,2,3,4,5,6,7", {"npu_count": 8.0}),
                                         (2, "0,1,2,3,4,5,6,7", {"visible_devices": ["0"]}),
                                         (2, "0,1,2,3,4,5,6,7", {"npu_selection": "automatic"}),
                                         (2, "0,1,2,3", {}),
                                         (2, "0", {"tensor_parallel_size": True}),
                                         (2, "0,1,2,3,4,5,6,7", {"data_parallel_size": 2}),
                                         (2, "0,1,2,3,4,5,6,7", {"tensor_parallel_size": None})):
            with self.subTest(cards=cards, changes=changes):
                (session / "physical-npus.txt").write_text(cards)
                (session / "case.json").write_text(json.dumps(dict(case, **changes)))
                result = subprocess.run([sys.executable, ROOT / "scripts/daily/finalize.py", session, "0", "passed"],
                                        env=dict(os.environ, UCM_CASE_PLAN=str(plan)), capture_output=True)
                self.assertEqual(result.returncode, expected, result.stderr)
                record = plans.read(session / "daily-result.json")
                self.assertEqual(record["phase"], "report-validation" if expected else "passed")
        self.assertEqual(plans.read(plan), frozen)

    def test_completion_never_depends_on_weight_format(self):
        for collector, events in (("block", []), ("layer", []), ("ranges", ["range-error"]),
                                  ("direct_prefetch", ["prefetch-submitted"]),
                                  ("direct_prefetch", ["prefetch-load", "prefetch-load-error"]),
                                  ("direct", ["direct-load:0:2:0", "direct-load:0:2:1"])):
            with self.subTest(collector=collector):
                case = self.cases[collector].copy()
                case.pop("weight_format", None)
                self.samples(case)
                self.verify(case)
                path = self.output / "readback/io.json"
                path.write_text(json.dumps(dict(plans.read(path), callbacks=events)))
                with self.assertRaisesRegex(ValueError, "callbacks"):
                    self.verify(case)
        case = self.cases["ranges"]
        self.samples(case)
        path = self.output / "write-engine.log"
        path.write_bytes(path.read_bytes().replace(b'"results": [16', b'"results": [15'))
        with self.assertRaisesRegex(ValueError, "engine log"):
            self.verify(case)

    def test_counters_are_recomputed_and_minimums_use_signal_or_metric_names(self):
        for collector in ("block", "native_layers", "layer", "ranges", "hicache"):
            case = self.cases[collector]
            with self.subTest(collector=collector):
                self.samples(case, value=0)
                with self.assertRaisesRegex(ValueError, "counters"):
                    self.verify(case)
        case = self.cases["native_layers"]
        metric = cache_evidence.READ[0]
        for threshold in (metric, "external_hit"):
            custom = dict(case, minimum_deltas={"readback": {threshold: 8}})
            self.samples(custom, value=7)
            with self.assertRaisesRegex(ValueError, "counters"):
                self.verify(custom)
            self.samples(custom, value=8)
            self.verify(custom)

    def test_all_writes_must_survive_until_readback_even_if_only_one_was_accessed(self):
        for collector, case in self.cases.items():
            with self.subTest(collector=collector):
                self.samples(case)
                write = self.output / "write"
                read = self.output / "readback"
                objects = ["cached.bin", "second.bin"]
                path = write / "io.json"
                path.write_text(json.dumps(dict(plans.read(path), objects=objects)))
                (write / "files-after.json").write_text(json.dumps(objects))
                (read / "files-after.json").write_text(json.dumps(objects))
                with self.assertRaisesRegex(ValueError, "objects"):
                    self.verify(case)
                (read / "files-before.json").write_text(json.dumps(objects + ["unrelated.bin"]))
                self.verify(case)

    def test_invalid_metrics_missing_snapshots_and_foreign_objects_fail_closed(self):
        case = self.cases["native_layers"]
        self.samples(case, value=1)
        read = self.output / "readback"
        path = read / "observations.json"
        base = plans.read(path)
        for bad in (None, True, "1", float("inf"), float("nan"), -1, 2):
            metrics = {**base["metrics"], cache_evidence.READ[0]: bad}
            path.write_text(json.dumps(dict(base, metrics=metrics)))
            with self.subTest(value=bad), self.assertRaises(ValueError):
                self.verify(case)
        error = cache_evidence.ERRORS[0]
        path.write_text(json.dumps(dict(base, metrics={**base["metrics"], error: 1})))
        with (read / "metrics-after.txt").open("a") as stream:
            stream.write(f"{error} 1\n")
        with self.assertRaisesRegex(ValueError, "counters"):
            self.verify(case)
        self.samples(case)
        (read / "files-before.json").write_text('["some-other-object"]')
        with self.assertRaisesRegex(ValueError, "objects"):
            self.verify(case)
        self.samples(case)
        (read / "metrics-before.txt").unlink()
        with self.assertRaises(OSError):
            self.verify(case)

    def test_duplicate_counter_cannot_hide_an_error_or_double_count_a_rank(self):
        read = self.output / "readback"
        path = read / "observations.json"
        error = cache_evidence.ERRORS[0]
        snapshot = read / "metrics-after.txt"
        for name, case in self.cases.items():
            self.samples(case)
            base = plans.read(path)
            path.write_text(json.dumps(dict(base, metrics={**base["metrics"], error: 0})))
            saved = snapshot.read_text()
            for label in ("", '{rank="1"}'):
                raw = f"{error}{label} 1\n{error}{label} 0\n"
                with self.subTest(collector=name, label=label):
                    with self.assertRaisesRegex(case_probe.Incomplete, "Duplicate"):
                        case_probe.counters(raw)
                    snapshot.write_text(saved + raw)
                    with self.assertRaisesRegex(ValueError, "Duplicate"):
                        self.verify(case)
            snapshot.write_text(saved + f'{error}{{rank="0"}} 0\n{error}{{rank="1"}} 0\n')
            self.verify(case)

    def test_only_historical_totals_are_eligible_for_legacy_validation(self):
        case = self.cases["native_layers"]
        for phase in ("write", "readback"):
            folder = self.output / phase
            folder.mkdir()
            checks = dict.fromkeys(criteria.required_checks(case["id"], phase, case), True)
            report = dict(case_id=case["id"], checked=len(checks), passed=len(checks), failed=0, checks=checks)
            (folder / "test-report.json").write_text(json.dumps(report))
        legacy = case.copy()
        legacy.pop("report_version")
        self.verify(legacy)
        for version in (2, None, False, 3):
            with self.subTest(version=version), self.assertRaises(ValueError):
                self.verify(dict(case, report_version=version))
