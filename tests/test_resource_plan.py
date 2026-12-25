"""Reproduce site verification after adaptive admission, without an NPU or a network."""
import json
from pathlib import Path, PurePosixPath
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/daily"))
import nightly
import execution_archive
import plans
import tc02_acceptance as acceptance
import trial_budget
from test_trial_budget import host


class ResourcePlan(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "batch.sample"
        self.folder.mkdir()
        self.site = self.folder.parent / "nightly.json"
        self.site.write_text(json.dumps(dict(version=2, environment="a5", mode="script",
                                             resources={"exclusive": False},
                                             images={"minimax": "sha256:" + "a" * 64})))
        self.cfg = plans.load(self.site)
        self.name = "TC-02"
        with patch.object(nightly, "Path", PurePosixPath):
            self.row = nightly.expand_case(self.cfg, self.name)

    def record(self, free):
        row = dict(self.row)
        with patch.object(trial_budget.subprocess, "check_output", return_value=host([free] * 8)):
            observation = trial_budget.apply(row, {"UCM_SHARED_HBM_RESERVE_GIB": "8"})
        version, source = "0.1.0rc16", "b" * 40
        package = dict(version=version, source_sha=source, sha256="c" * 64,
                       base=acceptance.releases.release_base("wheel", version))
        entry = dict(phase="passed", status="passed", planSha256=plans.digest(row["profile"]),
                     session="synthetic", frameworkCommit="synthetic")
        report = dict(batch=self.folder.name, host=dict(os="Linux", architecture="aarch64"),
                      phase="finished", caseStatus="passed", status="passed", exitCode=0,
                      enabledCases=[self.name], started=1, finished=2, trial=False, exclusive=False,
                      mode="script", rc={"status": "not-applicable"}, source=source,
                      cases={self.name: entry}, candidates={"wheel": package},
                      sharedHbm={self.name: observation}, artifacts={self.name: "wheel"},
                      repositories={"wheel": dict(status="ready", version=version, download="verified")},
                      **plans.identities(self.cfg, self.site.read_bytes()))
        self.assertTrue(execution_archive.record(self.folder, report, nightly.save))
        return report

    def review(self, report):
        with (patch.object(acceptance, "history", return_value=[(1, self.folder, report)]),
              patch.object(acceptance, "timer_matches", return_value=False),
              patch.object(acceptance, "receipt", return_value=False),
              patch.object(acceptance.input_evidence.artifact_mirror, "configured", return_value=""),
              patch.object(acceptance, "resources_released", return_value=True),
              patch.object(acceptance, "verify_case", return_value="synthetic") as verify,
              patch.object(nightly, "Path", PurePosixPath),
              patch.object(nightly, "verify_runtime", return_value="synthetic") as runtime,
              patch.object(trial_budget.subprocess, "check_output", side_effect=AssertionError("live NPU"))):
            verdict = acceptance.check(self.folder.parent, self.site)
            return verdict, verify.call_count, runtime

    def test_frozen_budget_is_replayed_before_checking_functional_evidence(self):
        for free, expected in [(76658, .515625), (100000, .695312), (125000, .85)]:
            with self.subTest(free=free):
                report = self.record(free)
                verdict, calls, runtime = self.review(report)
                self.assertEqual((verdict.get("reason"), calls), ("shared-npu", 1))
                self.assertEqual(verdict["functionalStatus"], "passed")
                self.assertEqual(verdict["status"], "incomplete")
                row = runtime.call_args.args[2]
                self.assertEqual(row["profile"]["npu_policy"]["gpu_memory_utilization"], expected)
                self.assertEqual(row["min_free_hbm_mb"], report["sharedHbm"][self.name]["minFreeMiB"])
                self.assertEqual(self.row["profile"]["npu_policy"]["gpu_memory_utilization"], .85)

    def test_changed_summary_or_invalid_recomputed_budget_is_never_accepted(self):
        for key, value in (("budgetMiB", 1), ("freeMiB", {"0": 1}), ("cap", 1),
                           ("totalMiB", 0), ("reserveMiB", 1), ("utilization", True)):
            with self.subTest(key=key):
                report = self.record(76658)
                report["sharedHbm"][self.name][key] = value
                self.assertEqual(execution_archive.verify(self.folder, report), "incomplete")
                self.assertEqual(self.review(report)[1], 0)
                self.assertTrue(execution_archive.record(self.folder, report, nightly.save))
                self.assertEqual(self.review(report)[1], 0)

    def test_dynamic_allocation_belongs_to_one_instance_and_excludes_promotion(self):
        original = json.dumps(self.row)
        report = {}
        with patch.object(trial_budget.subprocess, "check_output", return_value=host([76658] * 8)):
            launched = trial_budget.allocate(self.row, {"UCM_SHARED_HBM_RESERVE_GIB": "8"}, observations=report)
        self.assertEqual(json.dumps(self.row), original)
        self.assertEqual(report["sharedHbm"][self.name], launched["shared_hbm"])
        self.assertEqual(nightly.promotion.exclusion(dict(report, exclusive=True), plans.rules()), "shared-npu")

    def test_missing_observation_or_other_plan_change_is_not_ignored(self):
        for field in ("missing", "digest"):
            report = self.record(76658)
            if field == "missing":
                del report["sharedHbm"]
            else:
                report["cases"][self.name]["planSha256"] = "0" * 64
            self.assertTrue(execution_archive.record(self.folder, report, nightly.save))
            result, calls, _ = self.review(report)
            self.assertEqual((result["reason"], calls), ("case-plan-mismatch", 0))
