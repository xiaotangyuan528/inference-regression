"""The notification adapter is always replaced. No outbound request is made."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parents[1] / "scripts/daily"
sys.path.insert(0, str(HERE))


class Notifications(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        for key, value in (("run-id", "batch.fixture"), ("mode", "dsh"), ("exit-code", "2")):
            (self.folder / key).write_text(value)
        self.report = dict(batch="batch.fixture", status="incomplete", phase="finished",
                           cases={"TC-03": dict(status="incomplete", phase="install", runId="fixture-run")})
        (self.folder / "summary.json").write_text(json.dumps(self.report))

    def test_batch_summary_and_business_receipt(self):
        (self.folder / "mode").unlink()
        for reply in (b'{"success":true}', b'{"success":false}', b"ok"):
            with self.subTest(reply=reply), patch("urllib.request.build_opener") as opener, patch.dict(
                    os.environ, UCM_XIAOLUBAN_TOKEN="fixture-token", UCM_XIAOLUBAN_RECEIVER="fixture"), patch.object(
                    sys, "argv", ["xiaoluban.py", str(self.folder), "2"]), contextlib.redirect_stdout(io.StringIO()):
                response = opener.return_value.open.return_value.__enter__.return_value
                response.status = 200
                response.read.return_value = reply
                if reply == b'{"success":true}':
                    runpy.run_path(str(HERE / "xiaoluban.py"))
                else:
                    with self.assertRaises(SystemExit):
                        runpy.run_path(str(HERE / "xiaoluban.py"))
                request = opener.return_value.open.call_args.args[0]
                body = json.loads(request.data)
                self.assertIn("TC-03 incomplete", body["content"])
                self.assertIn("fixture-run", body["content"])
                self.assertNotIn("DSH", body["content"])
                self.assertNotIn("fixture-token", body["content"])

    @unittest.skipUnless(sys.platform.startswith("linux"), "The receipt uses flock")
    def test_no_automatic_redelivery(self):
        def invoke(*extra):
            with patch.object(sys, "argv", ["notify.py", str(self.folder), *extra]), self.assertRaises(SystemExit):
                runpy.run_path(str(HERE / "notify.py"))
        with patch.object(subprocess, "run", side_effect=[Mock(returncode=1), Mock(returncode=0)]) as delivery:
            invoke()
            invoke()
            self.assertEqual(delivery.call_count, 1)
            invoke("--retry-unknown")
            invoke("--retry-unknown")
            self.assertEqual(delivery.call_count, 2)
        self.assertEqual(json.loads((self.folder / "notification.json").read_text()), {"state": "confirmed"})
        self.assertEqual((self.folder / "exit-code").read_text(), "2")
