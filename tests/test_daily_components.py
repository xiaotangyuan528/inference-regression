"""Independently enabled checks on a single, auditable engine lifecycle."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from test_aisbench import NAME, ROOT, SITE, select, fake_measurement
import batch_view
import engine_adapters
import images
import nightly
import perf_client
import plans
import run_options
import scenarios
import service_review
import test_daily_assembly


class ComponentPlans(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "testcases"
        shutil.copytree(ROOT / "testcases", self.root)
        self.case = self.root / "kvclient" / NAME
        self.site = dict(plans.read(SITE), test_root=str(self.root), enabled_cases=[NAME])

    def configure(self, settings, *, trial=None, tolerant=False):
        spec = dict(self.site, tests={NAME: settings})
        return (trial or run_options.Selection()).configure(SITE, json.dumps(spec), tolerant=tolerant)

    def test_existing_functional_sites_are_identical_when_performance_is_off(self):
        for path in (SITE, ROOT / "config/sites/a5-daily.json", ROOT / "config/single-image-site.json"):
            for mode in ("script", "dsh"):
                with self.subTest(site=path.name, mode=mode):
                    old = dict(plans.read(path), mode=mode)
                    baseline = plans.site_config(old)
                    off = {name: {"performance": False} for name in baseline["enabled_cases"]}
                    with patch.object(perf_client, "image_probe", side_effect=AssertionError("performance probe")), \
                            patch.object(images.subprocess, "run") as docker:
                        current = plans.site_config(dict(old, tests=off))
                        self.assertEqual(current, baseline)
                        for name in current["enabled_cases"]:
                            case = current["cases"][name]["profile"]
                            images.dependencies("image", case, None)
                            self.assertNotIn("aisbench", str(docker.call_args).lower())

    def test_perf_only_needs_no_functional_inputs_even_for_explicit_trial(self):
        file = self.case / "case.yaml"
        file.write_text(file.read_text() + "\nverifier: verify.py\nscenario: missing\ndataset: local\n")
        for flags, trial in (({"functional": False}, None), ({}, select("hbm"))):
            with self.subTest(flags=flags):
                cfg = self.configure(flags, trial=trial)
                profile = cfg["cases"][NAME]["profile"]
                self.assertNotIn("prompt", profile)
                self.assertNotIn("verifier", profile)
                self.assertNotIn("write", scenarios.action_names(profile))
                plans.stage(self.root / ("trial" if trial else "regular"), cfg, NAME, profile)

    def test_disabled_case_never_opens_its_inputs(self):
        self.site["enabled_cases"].append("TC-03")
        (self.case / "case.yaml").write_text("bad: [")
        cfg = self.configure({"functional": False, "performance": False})
        self.assertNotIn(NAME, cfg["errors"])
        self.assertEqual(cfg["enabled_cases"], ["TC-03"])

    def test_client_concurrency_cannot_override_engine_settings(self):
        workload = self.root / "common/performance/prefix90.yaml"
        baseline = self.configure({"performance": False})["cases"][NAME]["profile"]
        for active in (True, False):
            settings = {"functional": active}
            original = self.configure(settings)["cases"][NAME]["profile"]
            workload.write_text(workload.read_text().replace("concurrency: 2", "concurrency: 4"))
            other = self.configure(settings)["cases"][NAME]["profile"]
            self.assertEqual(other["performance"]["concurrency"], 4)
            self.assertEqual(engine_adapters.engine_args(original), engine_adapters.engine_args(other))
            if active:
                argv = engine_adapters.engine_args(baseline)
                self.assertEqual(str(other["max_num_seqs"]), argv[argv.index("--max-num-seqs") + 1])
            else:
                self.assertEqual(other["max_num_seqs"], 2)
            workload.write_text(workload.read_text().replace("concurrency: 4", "concurrency: 2"))

    def test_shared_block_conflict_keeps_the_original_functional_plan_and_budget(self):
        workload = self.root / "common/performance/prefix90.yaml"
        workload.write_text(workload.read_text().replace("block_size: 128", "block_size: 64"))
        baseline = self.configure({"performance": False})
        row = self.configure({}, tolerant=True)["cases"][NAME]
        self.assertIn("block_size", row["profile"].pop("test_issues")["performance"])
        self.assertEqual(row, baseline["cases"][NAME])
        isolated = self.configure({"functional": False})["cases"][NAME]["profile"]
        self.assertEqual(isolated["engine_options"]["block_size"], 64)
        path = self.root / "site.json"
        path.write_text(json.dumps(dict(self.site, tests={NAME: {}})))
        with redirect_stdout(io.StringIO()) as log:
            self.assertEqual(nightly.preview(path), 2)
        view = json.loads(log.getvalue())
        self.assertIn(NAME, view["errors"])
        self.assertEqual(view["budget"], nightly.batch_limits({NAME: {**baseline["defaults"], **row}}, baseline))

    def test_client_is_required_for_check_and_performance_only_but_optional_for_joint_execution(self):
        pins = images.toolchain.read()
        labels = {"kvclient.daily." + k: pins[k] for k in ("node", "dsh")}
        with patch.object(images, "image_metadata", return_value={"Config": {"Labels": labels}}), \
                patch.object(images.subprocess, "run"), patch.object(perf_client, "image_probe", return_value="") as probe:
            for check, functional in ((True, True), (False, True), (False, False)):
                case = self.configure({"functional": functional})["cases"][NAME]["profile"]
                images.Catalog(require_performance=check).prepare("image", None, case, None)
                self.assertEqual(probe.call_args.kwargs["optional"], functional and not check)

    def test_workload_symlink_loop_does_not_block_functional_cases(self):
        self.site["enabled_cases"] = ["TC-01", NAME, "TC-03", "TC-04"]
        baseline = self.configure({"performance": False})["cases"]
        folder = self.root / "common/performance"
        for target in (folder / "prefix90.yaml", folder):
            with self.subTest(target=target.name):
                target.rename(target.with_suffix(".original"))
                target.symlink_to(target.name, target_is_directory=target == folder)
                cfg = self.configure({}, tolerant=True)
                self.assertIn("performance", cfg["cases"][NAME]["profile"].pop("test_issues"))
                self.assertEqual(cfg["cases"], baseline)
                perf = self.configure({"functional": False}, tolerant=True)
                self.assertIn(NAME, perf["errors"])
                self.assertEqual(perf["cases"], {k: v for k, v in baseline.items() if k != NAME})

    def test_invalid_switch_does_not_guess_which_test_to_run(self):
        cfg = self.configure({"functional": 1}, tolerant=True)
        self.assertNotIn(NAME, cfg["cases"])
        self.assertIn(NAME, cfg["errors"])
        cfg = self.configure({"functional": False, "performance": {"workload": "missing"}}, tolerant=True)
        self.assertNotIn(NAME, cfg["cases"])
        self.assertIn(NAME, cfg["errors"])


class ComponentBatches(unittest.TestCase):
    def setUp(self):
        group = self.group = test_daily_assembly.Mixed()
        self.addCleanup(group.doCleanups)
        group.setUp()
        group.host.fake_measurement = fake_measurement
        group.host.resources.update(launchEnv={}, modelPath="/data/MiniMax", modelVariant="w8a8", weightBytes=12)
        group.site.update(enabled_cases=[NAME], tests={NAME: {}})

    def test_performance_unsupported_preserves_mooncake_and_next_functional_case(self):
        group = self.group
        group.site.update(enabled_cases=["TC-03", NAME], tests={"TC-03": {}}, execution_order="assigned")
        with redirect_stdout(io.StringIO()):
            report = group.launch(2)
        self.assertEqual(group.calls, ["TC-03", NAME])
        view = batch_view.review(group.folder, report)
        self.assertEqual(view["status"], "verified")
        self.assertEqual(view["caseStatus"], "incomplete")
        self.assertCountEqual(view["functionalEvidence"], ["TC-03", NAME])
        self.assertCountEqual(view["resourcesReleased"], ["TC-03", NAME])
        self.assertEqual(view["testStatus"]["TC-03"], {"functional": "passed", "performance": "incomplete"})
        self.assertEqual(report["cases"]["TC-03"]["processExit"], 0)
        self.assertEqual(report["cases"]["TC-03"]["exitCode"], 2)
        self.assertNotIn("performanceEvidence", view)
        report["cases"]["TC-03"]["testIssues"]["performance"] = "altered"
        self.assertEqual(batch_view.review(group.folder, report)["status"], "incomplete")

    def test_check_cannot_mark_unavailable_performance_ready(self):
        group = self.group
        group.site["tests"][NAME] = {"performance": {"workload": "missing"}}
        with redirect_stdout(io.StringIO()):
            report = group.launch(2, check=True)
        self.assertEqual(group.calls, [])
        entry = report["cases"][NAME]
        self.assertEqual(entry["phase"], "configuration")
        self.assertEqual(entry["status"], "incomplete")
        self.assertIn("performance", entry["testIssues"])

    def test_missing_functional_dataset_cannot_block_valid_measurements_or_pass(self):
        group = self.group
        with patch.object(plans, "dataset", side_effect=ValueError("no functional questions")), \
                redirect_stdout(io.StringIO()):
            report = group.launch(2)
        view = batch_view.review(group.folder, report)
        self.assertEqual(view["status"], "verified")
        self.assertEqual(view["caseStatus"], "incomplete")
        self.assertEqual(view["functionalEvidence"], [])
        self.assertEqual(view["testStatus"][NAME], dict(functional="incomplete", external="passed", hbm="passed"))
        self.assertEqual(set(view["performanceEvidence"][NAME]), {"external", "hbm"})

    def test_unreleased_joint_engine_blocks_following_case_even_if_measurements_pass(self):
        group = self.group
        group.site.update(enabled_cases=[NAME, "TC-03"], execution_order="assigned")
        group.host.release.return_value = dict(status="container-still-present")
        with patch.object(test_daily_assembly.ascend_devices, "container_present", return_value=True), \
                redirect_stdout(io.StringIO()):
            report = group.launch(2)
        view = batch_view.review(group.folder, report)
        self.assertEqual(group.calls, [NAME])
        self.assertNotIn("runId", report["cases"]["TC-03"])
        self.assertEqual(view["caseStatus"], "incomplete")
        self.assertEqual(view["resourcesReleased"], [])
        self.assertEqual(view["status"], "incomplete")

    def scheduled(self):
        group = self.group
        group.env.update(INVOCATION_ID="e" * 32, TRIGGER_UNIT="kvclient-daily.timer",
                         TRIGGER_TIMER_REALTIME_USEC=str(int(group.start * 1e6)))
        with redirect_stdout(io.StringIO()):
            report = group.launch()
        view = batch_view.review(group.folder, report)
        def inspect(timer):
            with patch.object(service_review.scheduler, "journal_matches", return_value=True), \
                    patch.object(service_review.scheduler, "timer_matches", return_value=timer):
                return service_review.inspect(group.folder, report, view, [])
        return report, view, inspect

    def test_functional_service_result_keeps_legacy_shape(self):
        self.group.site.pop("tests")
        _, view, inspect = self.scheduled()
        self.assertEqual(view["functionalEvidence"], [NAME])
        self.assertNotIn("testStatus", view)
        service = inspect(True)
        self.assertEqual(service["result"], "passed")
        self.assertNotIn("functionalStatus", service)

    def test_scheduled_performance_only_verifies_execution_not_functional_acceptance(self):
        self.group.site["tests"][NAME] = {"functional": False}
        report, view, inspect = self.scheduled()
        self.assertEqual(inspect(True)["result"], "passed")
        self.assertEqual(inspect(True)["functionalStatus"], "disabled")
        self.assertEqual(inspect(False)["result"], "unconfirmed")
        self.assertEqual(view["functionalEvidence"], [])
        with patch.dict(report, trial=True):
            self.assertEqual(inspect(True)["result"], "unconfirmed")
        with patch.dict(report, triggerKind="manual"):
            self.assertEqual(inspect(True)["result"], "unconfirmed")
        del view["performanceEvidence"][NAME]["external"]
        self.assertEqual(inspect(True)["result"], "unconfirmed")