"""Run reusable test actions twice, including the evidence presented to the host."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tasks/daily"), str(ROOT / "scripts/daily")]
import case_probe
import case_evidence
import dispatch
import plans
import reference_data as data
import scenarios


class ComposedActions(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.plan = plans.definition("TC-02")
        original = self.plan["prompt"]
        self.row = dict(original, id="city", rule="exact", accepted_answers=["Shanghai"])
        self.number = dict(original, id="year", rule="integer", fact="The year is 2016.",
                           question="Which year?", accepted_answers=["2016"])
        self.plan["prompt"] = {"questions": [self.row, self.number]}
        self.plan["workflow"] = scenarios.workflow(
            ["start", "request", "write", "restart", "readback", "restart", "readback"])
        self.logs = (f"Init UCMLayerWiseConnector.\nSet AsuStore::TransProviderBackend to fake.\n"
                     f"Set AsuStore::FakeBackendPath to {self.cache}.\n")
        for name in scenarios.engine_logs(self.plan):
            (self.root / (name + ".log")).write_text(self.logs, encoding="utf8")

    def execute(self, step, wrong=False):
        folder = self.root / step
        folder.mkdir()
        index = 0
        node = scenarios.invocation(self.plan, step)
        writing = node.action == "write"

        def respond(req, timeout):
            nonlocal index
            if req.data:
                question = self.plan["prompt"]["questions"][index]
                expected = data.payload(self.plan, question, node.step if node.action == "request" else node.writer)
                self.assertEqual(expected, json.loads(req.data))
                if writing:
                    (self.cache / (node.writer + question["id"] + ".bin")).write_bytes(b"data")
                answer = ["Shanghai", "2017" if wrong else "+02016"][index]
                index += 1
                return io.BytesIO(json.dumps({"choices": [{"message": {"content": answer}}]}).encode())
            names = case_probe.WRITE if writing else case_probe.READ
            return io.BytesIO("\n".join(key + " " + str(index) for key in names).encode())

        with patch.object(case_probe, "build_opener") as opener, patch.object(case_probe.evidence, "FileReads") as watch:
            opener.return_value.open.side_effect = respond
            watch.return_value.collect.side_effect = lambda: sorted(watch.call_args.args[1])
            with redirect_stdout(io.StringIO()):
                return case_probe.run(self.plan, folder, self.cache, self.root, "http://localhost")

    def verify(self):
        case_evidence.verify_assertions(self.root, self.plan["id"], self.plan)

    def test_bank_roundtrip_restarts_do_not_share_reports(self):
        for step in scenarios.report_phases(self.plan):
            self.assertEqual(self.execute(step), 0)
        self.verify()
        original = self.root / "readback/questions/year"
        second = self.root / "readback_2/questions/year"
        for filename in ("response-1.json", "test-report.json", "io.json", "request.json", "observations.json"):
            target = second / filename
            raw = target.read_bytes()
            target.unlink()
            with self.assertRaises(OSError):
                self.verify()
            target.write_bytes(raw)
        key = second / "test-report.json"
        shutil.copyfile(original / key.name, key)
        with self.assertRaisesRegex(ValueError, "sample"):
            self.verify()

    def test_failed_question_cannot_be_hidden(self):
        self.assertEqual(self.execute("request"), 0)
        self.assertEqual(self.execute("write", wrong=True), 1)
        self.assertGreater(plans.read(self.root / "write/test-report.json")["failed"], 0)
        with self.assertRaises(ValueError):
            self.verify()
        with self.assertRaisesRegex(case_probe.Incomplete, "successful write"):
            self.execute("readback")

    def test_host_rescores_and_checks_actual_cache_objects(self):
        for step in scenarios.report_phases(self.plan):
            self.assertEqual(self.execute(step), 0)
        for filename, value in (("response-1", {"choices": [{"message": {"content": "NOT Shanghai"}}]}),
                                ("io", {"objects": ["writeyear.bin"]})):
            directory = self.root / "readback_2"
            sample = directory / "questions/city" / (filename + ".json")
            summary = directory / (filename + ".json")
            originals = {p: p.read_bytes() for p in (sample, summary)}
            sample.write_text(json.dumps(value))
            changed = plans.read(summary)
            changed["questions"]["city"] = value
            summary.write_text(json.dumps(changed))
            with self.assertRaises(ValueError):
                self.verify()
            for path, contents in originals.items():
                path.write_bytes(contents)

    def test_new_cycle_reuses_actions_with_new_request_keys(self):
        self.plan["workflow"] = scenarios.workflow(["start", "write", "restart", "readback", "stop",
                                                   "start", "write", "restart", "readback", "stop"])
        (self.root / "write-engine_2.log").write_text(self.logs, encoding="utf8")
        for step in scenarios.report_phases(self.plan):
            self.assertEqual(self.execute(step), 0)
        self.verify()
        self.assertNotEqual(plans.read(self.root / "write/request.json"), plans.read(self.root / "write_2/request.json"))
        plan_path = self.root / "plan.json"
        plan_path.write_text(json.dumps(self.plan))
        with patch.dict(os.environ, UCM_CASE_PLAN=str(plan_path)):
            catalog = dispatch.load_profile("wheel")
        task = catalog["tasks"]["readback_2"]
        self.assertEqual(task["producers"]["engine"], "restart_2")
        self.assertEqual(task["producers"]["write_payload_2"], "write_2")
        self.assertEqual(task["action"], "readback")
        self.assertEqual(task["writer"], "write_2")
        self.assertEqual(catalog["artifacts"]["readback_2"], "readback_2/test-report.json")
        self.assertEqual(catalog["artifacts"]["write_payload_2"], "write_2/request.json")

    def test_rule_names_and_dataset_ids_are_validated(self):
        self.assertTrue(data.answer_matches("  Shanghai。", ["SHANGHAI"]))
        self.assertFalse(data.answer_matches("Shanghai.", ["Shanghai"], "exact"))
        self.assertFalse(data.answer_matches("不是 2016", ["2016"], "integer"))
        self.assertTrue(data.answer_matches("２０１６", ["2016"], "integer"))
        for row in (dict(self.number, id="city"), dict(self.number, id="../bad"),
                    dict(self.number, rule="python"), dict(self.number, accepted_answers=["yesterday"])):
            with self.assertRaises(ValueError):
                data.validate({"questions": [self.row, row]})
        for invalid in ({"questions": []}, [], {"questions": [self.row] * 33}, False):
            with self.assertRaises(ValueError):
                data.validate(invalid)

    def test_uncatalogued_ids_invalid_order_and_duplicate_reports_are_rejected(self):
        for seq in (["start", "write", "restart", "stop"], ["start", "write", "readback_2"],
                    ["start", "write", "stop", "request"], ["start", "write", "start"],
                    ["start", "write"] + ["request"] * 12):
            with self.assertRaises(ValueError):
                scenarios.workflow(seq)
        self.plan["workflow"][-1]["reports"] = ["readback/test-report.json"]
        with self.assertRaisesRegex(ValueError, "report path"):
            list(scenarios.invocations(self.plan))
