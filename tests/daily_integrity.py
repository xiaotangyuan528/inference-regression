"""Daily result integrity and missing-evidence regressions."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tasks/daily"))
import case_probe
import cache_evidence
import criteria
import plans

ROOT = Path(__file__).resolve().parents[1]


class Integrity(unittest.TestCase):
    def finalize(self, report=None, code=0, cases=None):
        with tempfile.TemporaryDirectory() as folder:
            session = Path(folder)
            (session / "run-id").write_text("run")
            (session / "mode").write_text("dsh")
            if report is not None:
                (session / "run").mkdir()
                (session / "run/result.json").write_text(json.dumps(report))
            if cases is not None:
                (session / "case.json").write_text('{"id":"TC-02"}')
                for phase, case in cases.items():
                    location = session / "run/output" / phase
                    location.mkdir(parents=True)
                    checks = {"answer_correct": True, "no_cache_errors": True}
                    if phase == "write":
                        checks.update(kvclient_write_observed=True, layerwise_write_observed=True)
                    else:
                        checks.update(external_hit=True, kvclient_load_observed=True,
                                      layerwise_wait_completed=True, written_objects_read=True)
                    if case == "answer-only":
                        case, checks = "TC-02", {"answer_correct": True}
                    (location / "test-report.json").write_text(json.dumps(dict(
                        case_id=case, checked=len(checks), passed=len(checks), failed=0, checks=checks
                    )))
            job = subprocess.run([sys.executable, str(ROOT / "scripts/daily/finalize.py"),
                                  folder, str(code), "workflow"])
            summary = json.loads((session / "daily-result.json").read_text())
            return job.returncode, summary["exitCode"], summary["status"]

    def test_all_cases_require_each_business_check(self):
        for name in plans.discover(plans.CASES, ["kvclient"])[0]:
            for phase in ("write", "readback"):
                keys = criteria.required_checks(name, phase)
                data = dict(case_id=name, checks=dict.fromkeys(keys, True),
                            checked=len(keys), passed=len(keys), failed=0)
                self.assertTrue(criteria.valid_report(data, name, phase))
                self.assertFalse(criteria.valid_report(dict(data, skipped=1), name, phase))
                for missing in keys:
                    other = keys - {missing}
                    incomplete = dict(data, checks=dict.fromkeys(other, True),
                                      checked=len(other), passed=len(other))
                    self.assertFalse(criteria.valid_report(incomplete, name, phase))

    def test_missing_report(self):
        self.assertEqual(self.finalize(), (2, 2, "incomplete"))

    def good_report(self):
        steps = {k: {"state": "succeeded"} for k in (
            "download", "install", "start", "write", "restart", "readback"
        )}
        return dict(runId="run", exitCode=0, status="passed", steps=steps,
                    cleanup={"status": "clean"}, violations=[], interrupted=False)

    def test_success_and_incomplete_steps(self):
        report = self.good_report()
        self.assertEqual(self.finalize(report), (0, 0, "passed"))
        del report["steps"]["restart"]
        self.assertEqual(self.finalize(report), (2, 2, "incomplete"))

    def test_case_evidence_must_belong_to_same_case(self):
        report = self.good_report()
        cases = {"write": "TC-02"}
        self.assertEqual(self.finalize(report, cases=cases), (2, 2, "incomplete"))
        cases["readback"] = "answer-only"
        self.assertEqual(self.finalize(report, cases=cases), (2, 2, "incomplete"))
        cases["readback"] = "TC-03"
        self.assertEqual(self.finalize(report, cases=cases), (2, 2, "incomplete"))
        cases["readback"] = "TC-02"
        self.assertEqual(self.finalize(report, cases=cases), (0, 0, "passed"))

    def test_conflicting_report(self):
        for field, value in (("runId", "old"), ("exitCode", 1), ("status", "incomplete")):
            report = self.good_report()
            report[field] = value
            self.assertEqual(self.finalize(report), (2, 2, "incomplete"))

    def test_failed_report(self):
        report = dict(runId="run", exitCode=1, status="failed", steps={"write": {"state": "failed"}})
        self.assertEqual(self.finalize(report, 1), (0, 1, "failed"))

    def test_hla_initialization(self):
        self.assertTrue(case_probe.LAYERWISE_CONNECTOR.search("UCMHybridLinearAttentionLayerWiseConnector initialized"))
        self.assertFalse(case_probe.LAYERWISE_CONNECTOR.search("UCMHybridLinearAttentionConnector initialized"))

    def test_sglang_cannot_pass_with_vllm_metrics(self):
        cache = Path("/run/cache")
        logs = f"AsuStore::TransProviderBackend to fake. AsuStore::FakeBackendPath to {cache}."
        case = dict(engine="sglang", connector="ucm", layerwise=True)
        for phase in ("write", "readback"):
            _, missing = cache_evidence.assess(case, phase, {
                case_probe.WRITE[1]: 10, case_probe.READ[2]: 10, cache_evidence.PREFETCH: 10,
            }, logs, [], ["a.bin"], cache)
            self.assertTrue(missing)


if __name__ == "__main__":
    unittest.main()
