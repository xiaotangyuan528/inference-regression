"""Exercise the installed template, both UCM phases and the real rc10 failure."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASK = ROOT / "tasks/daily"
sys.path.insert(0, str(TASK))
import fake_store
import engine_health


class FakeNamespace(unittest.TestCase):
    def test_template_survives_start_restart(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            profile, target = root / "profile.json", root / "ucm.yaml"
            for mode in (True, False):
                profile.write_text(json.dumps({"layerwise": mode}))
                for phase in ("start", "restart"):
                    with self.subTest(mode=mode, phase=phase):
                        transfer = fake_store.prepare(TASK / "fake.yaml", target, profile, str(root / "cache"))
                        self.assertEqual(transfer["kv_connector_extra_config"]["UCM_CONFIG_FILE"], str(target))
                        cfg = yaml.safe_load(target.read_text())
                        self.assertIs(cfg["use_layerwise"], mode)
                        store = cfg["ucm_connectors"][0]["ucm_connector_config"]
                        self.assertEqual(store["kv_ns_ids"], "100")
                        self.assertEqual(store["asu_ids"], [1])
                        self.assertEqual(store["asu_fake_backend_path"], str(root / "cache"))
                        self.assertIs(store["asu_fake_backend_complete_immediately"], False)
        for entry in ("tasks/daily/install.sh", "scripts/run-fake-wheel.sh"):
            script = (ROOT / entry).read_text(encoding="utf-8")
            self.assertIn('fake.yaml"', script)
            self.assertNotIn('kv_ns_ids:', script)

    def test_validate_before_loading_model(self):
        store = dict(store_pipeline="ASU", asu_mode="client", asu_trans_provider_backend="fake")
        fake_store.check_store(store)
        fake_store.check_store(dict(store, kv_ns_ids={"layer": "daily"}))
        for v in ([100], ["100"], None, 100, "", {}, {"layer": 100}, {1: "a"}):
            with self.subTest(v=v), self.assertRaisesRegex(ValueError, "kv_ns_ids"):
                fake_store.check_store(dict(store, kv_ns_ids=v))

    def test_mooncake_does_not_read_ucm_template(self):
        result = subprocess.check_output([sys.executable, str(TASK / "fake_store.py"), "/absent", "",
                                          "0", ""], env=dict(os.environ, UCM_ARTIFACT_KIND="mooncake"))
        self.assertEqual(json.loads(result), {})

    def test_ascend_failure_is_not_generic(self):
        text = ("(Worker_TP5 pid=1195) ERROR [multiproc_executor.py:1055] RuntimeError: "
                "-50000, kv_ns_ids must be a string or a dictionary of strings\nEngineCore failed to start.")
        self.assertEqual(engine_health.failure_code(text), "kv-namespace")
        self.assertIn("kv_ns_ids", engine_health.MESSAGES["kv-namespace"])
        self.assertIsNone(engine_health.failure_code("Info: kv_ns_ids: '100'"))
