import hashlib
import io
import json
import os
import sys
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/daily"))
import nightly
import preflight
import releases
import retention
import audit
import download

ROOT = Path(__file__).resolve().parents[1]


class Nightly(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "batch.fixture"
        self.folder.mkdir()
        self.path = self.root / "nightly.json"
        cfg = json.loads((ROOT / "examples/nightly.json").read_text())
        for key in cfg["images"]:
            cfg["images"][key] = "sha256:" + "a" * 64
        for row in cfg["cases"].values():
            row.update(model=str(self.root), mooncake=str(self.path))
        nightly.save(self.path, cfg)
        self.env = dict(UCM_NOTIFY_WHEN="off", UCM_DSH_API_KEY="private-key",
                        UCM_DSH_MODEL="test", UCM_DSH_UPSTREAM="http://localhost/v1/messages")
        self.item = dict(base="https://example.org", lock=hashlib.sha256(b"{}").hexdigest(),
                         source_sha="a" * 40, mooncake_sha=cfg["mooncake_sha"])
        self.choice = {"wheel": self.item, "mooncake": self.item}

    def test_matching(self):
        old = dict(self.item, source_sha="b" * 40)
        incompatible = dict(self.item, mooncake_sha="f" * 40)
        with patch.object(releases, "candidates", side_effect=[
                iter([self.item]), iter([old, incompatible, self.item])]):
            self.assertEqual(releases.select(["TC-01", "TC-04"], self.item["mooncake_sha"]), self.choice)
        with (patch.object(releases, "candidates", side_effect=[iter([self.item]), iter([old])]),
              self.assertRaises(ValueError)):
            releases.select(["TC-01", "TC-04"], self.item["mooncake_sha"])

    def test_numeric_order(self):
        data = dict(version="0.1.0rc10", runtime="ascend", backend="FAKE", source_sha="a" * 40,
                    filename="uc_manager_kvclient_fake-0.1.0rc10-cp312-cp312-linux_aarch64.whl", sha256="c"*64)
        with patch.object(releases, "tags", return_value=["kvclient-ascend-0.1.0rc9",
                          "other", "kvclient-ascend-0.1.0rc10"]), patch.object(
                              download, "urlopen", return_value=io.BytesIO(json.dumps(data).encode())):
            self.assertEqual(next(releases.candidates("wheel"))["version"], "0.1.0rc10")

    def test_changed_manifest(self):
        with (patch.object(download, "urlopen", return_value=io.BytesIO(b"changed")),
              self.assertRaisesRegex(ValueError, "changed")):
            download.download(self.item["base"], self.root, lock=self.item["lock"])
        self.assertFalse((self.root / "dist").exists())

    def test_image_pull_only_when_missing_and_pinned(self):
        image = "sha256:" + "a" * 64
        source = "registry.example.org/team/engine@sha256:" + "b" * 64
        record = dict(Id=image, Architecture="arm64", Config={})
        raw = json.dumps([record]).encode()
        missing = subprocess.CalledProcessError(1, "docker", stderr=b"No such image")
        with patch.object(preflight.subprocess, "check_output", return_value=raw), patch.object(
                preflight.subprocess, "run") as pull:
            self.assertEqual(preflight.image_metadata(image, source), record)
            pull.assert_not_called()
        with patch.object(preflight.subprocess, "check_output", side_effect=[missing, raw]), patch.object(
                preflight.subprocess, "run") as pull:
            self.assertEqual(preflight.image_metadata(image, source), record)
            pull.assert_called_once_with(["docker", "pull", source], timeout=1800, check=True)
        with patch.object(preflight.subprocess, "check_output", side_effect=missing), patch.object(
                preflight.subprocess, "run") as pull:
            for bad in (None, "engine:latest", "host/repo:tag", "https://user:pass@host/repo"):
                with self.assertRaises(ValueError):
                    preflight.image_metadata(image, bad)
            pull.assert_not_called()
        with (patch.object(preflight.subprocess, "check_output", side_effect=[missing, raw]),
              patch.object(preflight.subprocess, "run"), self.assertRaisesRegex(ValueError, "ARM64")):
            preflight.image_metadata("sha256:" + "c"*64, source)

    def test_resources(self):
        info = "| 1 910B3 | OK |\n| 0 0000:C1 | 0 0 / 0 3414 / 65536 |\nNo running processes found in NPU 1"
        self.assertEqual(preflight.cards(info, ["1"], 50000), {"1": 62122})
        for text in ("", info.replace("OK", "Error"), info.replace("3414", "31845"),
                     info.replace("No running", "Running")):
            with self.assertRaises(ValueError):
                preflight.cards(text, ["1"], 50000)

    def test_shards(self):
        nightly.save(self.root / "model.safetensors.index.json", {"weight_map": {"a": "one", "b": "two"}})
        (self.root / "one").write_bytes(b"a")
        with self.assertRaises(ValueError):
            preflight.check_weights(self.root)
        (self.root / "two").write_bytes(b"bb")
        self.assertEqual(preflight.check_weights(self.root), 3)

    @staticmethod
    def decisions(folder):
        workflow = json.loads((ROOT / "workflows/daily-wheel.json").read_text())
        nightly.save(folder / "manifest.json", dict(mode="dsh", runId=folder.name,
                     config={"dsh": {"maxDecisions": 16}}, workflow=workflow))
        steps = {}
        for i, spec in enumerate(workflow):
            name = spec["id"]
            steps[name] = dict(state="succeeded", exitCode=0)
            nightly.save(folder / (name + ".json"), steps[name])
            nightly.save(folder / f"decision-{i}.json", dict(action="run", step=name))
        nightly.save(folder / "decision-6.json", dict(action="tail", step="readback"))
        nightly.save(folder / "decision-7.json", dict(action="finish"))
        for path in folder.glob("decision-*.json"):
            path.with_suffix(".log").write_bytes(path.read_bytes())
        nightly.save(folder / "result.json", dict(runId=folder.name, steps=steps, cleanup={"status": "clean"},
                     interrupted=False, violations=[], orchestratorError=None, exitCode=0, status="passed"))

    def fake(self, cmd, env):
        self.assertEqual(cmd[-1], "dsh")
        name = env["UCM_DAILY_CASE"]
        self.assertEqual(env["UCM_RELEASE_LOCK"], self.item["lock"])
        run = "a" * 36
        session = self.root / ("daily-dsh.0000000" + name[-1])
        (session / run / "output").mkdir(parents=True)
        self.decisions(session / run)
        Path(env["UCM_SESSION_INDEX"]).write_text(str(session))
        (session / "run-id").write_text(run)
        (session / "exit-code").write_text("0")
        kind = "mooncake" if name in ("TC-03", "TC-04") else "wheel"
        (session / run / "output" / (kind + "-result.json")).write_text("{}")
        nightly.save(session / "case.json", {"id": name})
        nightly.save(session / "daily-result.json", dict(runId=run, mode="dsh", exitCode=0,
                                                         status="passed", phase="passed"))
        return Mock(returncode=0)

    def simulate(self, check=False, effects=None):
        with patch.object(releases, "select", return_value=self.choice), patch.object(
                preflight, "inspect", side_effect=effects, return_value={}), patch.object(
                nightly.subprocess, "run", side_effect=self.fake) as run:
            rc = nightly.batch(self.path, self.folder, self.env, check)
            self.assertEqual(run.call_count, 0 if check else (4 if effects else 5))
        text = (self.folder / "summary.json").read_text()
        self.assertNotIn("private-key", text)
        return rc, json.loads(text)

    def test_preflight_only(self):
        self.assertEqual(self.simulate(True)[1]["status"], "ready")

    def test_independent_failures(self):
        rc, report = self.simulate(effects=[{}, ValueError("busy"), {}, {}, {}])
        self.assertEqual(rc, 2)
        self.assertEqual(report["cases"]["TC-02"]["error"], "busy")
        self.assertEqual(report["cases"]["TC-05"]["status"], "passed")

    def test_missing_report(self):
        with patch.object(releases, "select", return_value=self.choice), patch.object(
                preflight, "inspect", return_value={}), patch.object(nightly.subprocess, "run", return_value=Mock(returncode=0)):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)

    def test_batch_cannot_pass_subset(self):
        cfg = json.loads(self.path.read_text())
        del cfg["cases"]["TC-02"]
        nightly.save(self.path, cfg)
        with patch.object(releases, "select") as select:
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
            select.assert_not_called()

    def test_reject_script_and_wrong_candidate(self):
        self.simulate()
        path = self.root / "daily-dsh.00000001"
        with self.assertRaises(ValueError):
            nightly.collect(path, "TC-01", 0, "d" * 64)
        report = json.loads((path / "daily-result.json").read_text())
        report["mode"] = "script"
        nightly.save(path / "daily-result.json", report)
        with self.assertRaises(ValueError):
            nightly.collect(path, "TC-01", 0, self.item["lock"])

    def test_decision_history_required(self):
        folder = self.root / "run"
        folder.mkdir()
        self.decisions(folder)
        self.assertEqual(nightly.verify_decisions(folder), 8)
        for file, invalid in (("decision-7", {"action": "run", "step": "readback"}),
                              ("decision-0", {"action": "tail", "step": "readback"}),
                              ("decision-1", {"action": "run", "step": "write"}),
                              ("readback", {"state": "failed", "exitCode": 1})):
            self.decisions(folder)
            nightly.save(folder / (file + ".json"), invalid)
            with self.assertRaises(ValueError):
                nightly.verify_decisions(folder)
        self.decisions(folder)
        (folder / "decision-3.json").unlink()
        with self.assertRaises((OSError, ValueError)):
            nightly.verify_decisions(folder)

    def test_missing_decision_log_blocks_batch(self):
        def run(cmd, env):
            process = self.fake(cmd, env)
            if env["UCM_DAILY_CASE"] == "TC-04":
                session = Path(Path(env["UCM_SESSION_INDEX"]).read_text())
                (session / ("a" * 36) / "decision-5.log").unlink()
            return process
        with patch.object(releases, "select", return_value=self.choice), patch.object(
                preflight, "inspect", return_value={}), patch.object(
                nightly.subprocess, "run", side_effect=run):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
        cases = json.loads((self.folder / "summary.json").read_text())["cases"]
        self.assertEqual(cases["TC-04"]["phase"], "report-validation")
        self.assertEqual(cases["TC-05"]["decisionCount"], 8)

    def test_any_host_exit_one_is_not_automatically_business_failure(self):
        for state, expected in (("incomplete", 2), ("failed", 1)):
            with self.subTest(state=state):
                name = "TC-01" if expected == 2 else "TC-02"
                index = self.folder / name
                session = self.root / ("daily-dsh." + name)
                session.mkdir()
                index.write_text(str(session))
                run = "b"*36
                (session / "run-id").write_text(run)
                (session / "exit-code").write_text("1")
                nightly.save(session / "daily-result.json", dict(runId=run, mode="dsh", exitCode=1,
                                                                status=state, phase="install"))
                with patch.object(preflight, "inspect", return_value={}), patch.object(
                        nightly.subprocess, "run", return_value=Mock(returncode=1)):
                    self.assertEqual(nightly.execute(name, dict(manifest_lock="unused"), [], {},
                                                     self.folder, {}, False), expected)

    def test_failure_summary_no_secret(self):
        gateway = self.root / "gateway" / "dsh-gateway.fixture"
        gateway.mkdir(parents=True)
        for fields, text in ((dict(status=200, incomplete=True, retry=False), "message_stop"),
                             (dict(event="transport_error"), "transport"),
                             (dict(status=407), "HTTP 407")):
            (gateway / "proxy.jsonl").write_text(json.dumps(dict(fields, extra="private-key")))
            reason = nightly.decision_failure(self.root, self.folder, "private-key")
            self.assertIn(text, reason)
            self.assertNotIn("private-key", reason)
        (self.folder / "decision-1.log").write_text("502 missing message_stop private-key")
        self.assertIn("message_stop", nightly.decision_failure(self.root, self.folder, "error"))

    def test_invalid_policy_keeps_evidence(self):
        for change in (dict(UCM_KEEP_DAYS="0"), dict(UCM_DAILY_INSECURE_DOWNLOADS="1"),
                       dict(UCM_DSH_UPSTREAM="https://private-key@example.org/v1/messages")):
            with patch.object(releases, "select") as select:
                self.assertEqual(nightly.batch(self.path, self.folder, dict(self.env, **change)), 2)
                select.assert_not_called()
            raw = (self.folder / "summary.json").read_text()
            self.assertNotIn("private-key", raw)
            self.assertEqual(json.loads(raw)["status"], "incomplete")

    def test_interrupted_batch_audit(self):
        self.assertEqual([r["batch"] for r in audit.pending(self.root)], [self.folder.name])
        self.simulate(check=True)
        self.assertEqual(list(audit.pending(self.root)), [])

    def test_notification_policy(self):
        with patch.object(nightly.subprocess, "run") as send:
            nightly.notify(self.folder, 0, {})
            nightly.notify(self.folder, 1, self.env)
            send.assert_not_called()
            nightly.notify(self.folder, 2, dict(self.env, UCM_NOTIFY_WHEN="failure"))
            self.assertNotIn("UCM_DSH_API_KEY", send.call_args.kwargs["env"])
            send.assert_called_once()

    def test_master_config(self):
        cfg = self.root / "mc.json"
        nightly.save(cfg, dict(master_server_address="127.0.0.1:50051", local_buffer_size=1024))
        with patch.object(preflight.socket, "create_connection") as connect:
            preflight.master(cfg)
            connect.assert_called_once_with(("127.0.0.1", 50051), timeout=5)
        nightly.save(cfg, dict(master_server_address="localhost:50051", local_buffer_size=0))
        with self.assertRaises(ValueError):
            preflight.master(cfg)

    def test_retention(self):
        rc, report = self.simulate()
        self.assertEqual(rc, 0)
        self.assertEqual(report["status"], "passed")
        old = time.time() - 3 * 86400
        report["finished"] = old
        nightly.save(self.folder / "summary.json", report)
        a, b = [Path(report["cases"][n]["session"]) for n in ("TC-01", "TC-02")]
        (b / "exit-code").write_text("1")
        for path in (a, b):
            os.utime(path, (old, old))
        retention.expire(self.root, 1)
        self.assertFalse(a.exists())
        self.assertTrue(b.exists())
        self.assertTrue((self.folder / "summary.json").exists())
