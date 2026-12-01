import importlib.util
import json
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("daily_dispatch", Path(__file__).resolve().parents[1] / "tasks/daily/dispatch.py")
dispatch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dispatch)


class HandoffTest(unittest.TestCase):
    def test_producer_and_consumer(self):
        profile = {"artifacts": {"a": "file"}, "tasks": {
            "produce": {"handler": "fixture", "inputs": [], "outputs": ["a"]},
            "consume": {"handler": "fixture", "inputs": ["a"], "outputs": []}}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(dispatch.subprocess, "run") as invoke:
            root = Path(tmp)
            invoke.return_value.returncode = 1
            self.assertEqual(dispatch.run(profile, "produce", [], root, "run1"), 1)
            self.assertFalse((root / "handoffs/a.json").exists())
            invoke.return_value.returncode = 0
            with self.assertRaises(ValueError):
                dispatch.run(profile, "produce", [], root, "run1")
            (root / "file").touch()
            dispatch.run(profile, "produce", [], root, "run1")
            self.assertEqual(json.loads((root / "handoffs/a.json").read_text())["producer"], "produce")
            dispatch.run(profile, "consume", [], root, "run1")
            with self.assertRaises(ValueError):
                dispatch.run(profile, "consume", [], root, "other")
            (root / "file").unlink()
            with self.assertRaises(ValueError):
                dispatch.run(profile, "consume", [], root, "run1")


class FinalizationTest(unittest.TestCase):
    def test_missing_report_and_outer_failure(self):
        finalizer = Path(__file__).resolve().parents[1] / "scripts/daily/finalize.py"
        audit = finalizer.with_name("audit.py")
        with tempfile.TemporaryDirectory() as tmp:
            session = Path(tmp) / "daily.abc"
            session.mkdir()
            (session / "run-id").write_text("fixture")
            (session / "mode").write_text("dsh")
            command = [sys.executable, str(finalizer), str(session)]
            self.assertEqual(subprocess.run([*command, "0", "passed"]).returncode, 2)
            run = session / "fixture"
            run.mkdir()
            (run / "result.json").write_text(json.dumps({"status":"passed","steps":{}}))
            subprocess.run([*command, "125", "docker-start"], check=True)
            summary = json.loads((session / "daily-result.json").read_text())
            self.assertEqual((summary["status"], summary["exitCode"]), ("incomplete", 125))
            scan = [sys.executable, str(audit), tmp]
            self.assertIn("awaiting-finalization", subprocess.check_output(scan, text=True))
            (session / "exit-code").write_text("125")
            self.assertEqual(subprocess.check_output(scan, text=True), "")


if __name__ == "__main__":
    unittest.main()
