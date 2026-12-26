"""Host-side isolation between the scheduled rollout and the catalog of draft cases."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import daily
import images
import nightly
import plans
import preflight
from run_options import Selection


class Rollout(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.site = self.base / "nightly.json"
        self.mc = self.base / "master.json"
        self.config = dict(version=2, mode="script", mooncake=str(self.mc), images={
            name: "sha256:" + char * 64 for name, char in zip(("minimax", "vllm", "sglang"), "abc")
        })
        self.mc.write_text(json.dumps(dict(master_server_address="127.0.0.1:16119", local_buffer_size=4096)))
        self.site.write_text(json.dumps(self.config))
        self.initial = self.site.read_bytes()
        self.ids = ["TC-02", "TC-01", "TC-03", "TC-04", "TC-05"]

    def preview(self, *options):
        stdout = StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(daily.main(["plan", "--config", str(self.site), *options]), 0)
        return json.loads(stdout.getvalue())

    def test_named_wheel_trials_preserve_tc02_and_keep_other_connectors_out(self):
        plan = self.preview("--group", "kvclient/ucm-next", "--replay-wheel", "0.1.0rc16")
        self.assertEqual(plan["enabledCases"], ["TC-01", "TC-05"])
        self.assertEqual(plan["scheduledCases"], ["TC-02"])
        self.assertTrue(plan["trial"])
        self.assertEqual(plan["trialGroup"], "kvclient/ucm-next")
        for name in plan["enabledCases"]:
            self.assertEqual(plan["cases"][name]["artifact"], "wheel")
            self.assertEqual(plan["cases"][name]["backend"], "FAKE")
        self.assertEqual(plan["cases"]["TC-01"]["transferMode"], "block")
        self.assertEqual(plan["cases"]["TC-05"]["transferMode"], "direct_batch_write_layer_load")
        all_ucm = self.preview("--group", "kvclient/ucm")
        self.assertEqual(all_ucm["enabledCases"], ["TC-02", "TC-01", "TC-05"])
        self.assertEqual(self.site.read_bytes(), self.initial)
        self.assertEqual(self.preview()["enabledCases"], ["TC-02"])

    def test_group_names_and_members_are_validated_before_running(self):
        for group in ("kvclient/missing", "kvclient/../a", "kvclient", "../ucm", "other/ucm"):
            with self.assertRaises(ValueError):
                Selection(group=group).configure(self.site, self.initial)
        with self.assertRaises(ValueError):
            Selection(group="kvclient/ucm", cases=("TC-02",)).configure(self.site, self.initial)
        (self.base / "kvclient").mkdir()
        (self.base / "kvclient" / "groups.yaml").touch()
        for members in ([], ["TC-02", "TC-02"], ["TC-99"]):
            with patch.object(plans, "read", return_value={"ucm": members}):
                with self.assertRaises(ValueError):
                    daily.run_options.group_cases(dict(test_root=str(self.base), suites=["kvclient"],
                                                       catalog={"TC-02": "kvclient"}), "kvclient/ucm")

    def test_catalog_preview_keeps_the_scheduled_subset_and_image_evidence_separate(self):
        original = self.preview()
        self.assertEqual(original["scheduledCases"], ["TC-02"])
        preview = self.preview("--all")
        self.assertEqual(preview["enabledCases"], self.ids)
        self.assertEqual(preview["scheduledCases"], ["TC-02"])
        for name, row in preview["cases"].items():
            self.assertIs(row["scheduled"], name == "TC-02")
            self.assertIs(row["enabled"], True)
            self.assertIs(row["imagePinConfigured"], True)
        self.assertEqual(self.site.read_bytes(), self.initial)
        self.assertEqual(self.preview(), original)
        self.config["images"]["vllm"] = "unverified:tag"
        self.site.write_text(json.dumps(self.config))
        partial = self.preview()
        self.assertFalse(partial["cases"]["TC-01"]["imagePinConfigured"])
        self.assertTrue(partial["cases"]["TC-02"]["imagePinConfigured"])
        self.assertEqual(partial["configurationSha256"], original["configurationSha256"])

    def test_no_all_case_execution_or_mixed_scope(self):
        for args in (["run", "--all"], ["check", "--case", "TC-03", "--all"]):
            with self.subTest(args=args), patch.object(daily.subprocess, "run") as call:
                with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                    daily.main(args)
                call.assert_not_called()
        with patch.object(daily.subprocess, "run") as call:
            daily.main(["check", "--all"])
            cmd = call.call_args[0][0]
            self.assertTrue({"--check", "--all", "UCM_AUTO_BUILD=0", "UCM_RC_PUBLISH=0"} <= set(cmd))
        folder = self.base / "attempt"
        folder.mkdir()
        with patch.object(nightly.preflight, "inspect") as inspect, redirect_stderr(StringIO()):
            self.assertEqual(nightly.batch(self.site, folder, {}, options=Selection(all_cases=True)), 2)
            inspect.assert_not_called()
        self.assertIn("--all", json.loads((folder / "summary.json").read_bytes())["error"])

    def test_all_five_are_checkable_and_a_missing_dependency_is_isolated(self):
        def inspect(row, name, env, archive, catalog):
            if name == "TC-04":
                raise ValueError("Missing SGLang Store")
            return dict(image=row["image"], model=row["profile"]["model"], tpSize=8)
        def choose(options, kinds, *args, started, timed, policies, polling):
            self.assertEqual(set(policies), kinds)
            self.assertIsNone(polling)
            self.assertGreater(started, 0)
            self.assertFalse(timed)
            self.assertEqual(kinds, {"wheel", "mooncake"})
            return dict(source="a"*40, candidates={k: dict(base="https://example.org", lock="b"*64, source_sha="a"*40)
                                                 for k in kinds}, repositories={k: dict(status="ready") for k in kinds})
        with patch.object(nightly.preflight, "inspect", side_effect=inspect), \
                patch.object(nightly.candidate_inputs, "select", side_effect=choose), \
                patch.object(nightly.releases, "stage") as stage, \
                patch.object(nightly.subprocess, "run") as docker, \
                redirect_stderr(StringIO()), redirect_stdout(StringIO()):
            self.assertEqual(nightly.batch(self.site, self.base, {"UCM_NOTIFY_WHEN": "off"}, check=True,
                                           options=Selection(all_cases=True)), 2)
            stage.assert_not_called()
            docker.assert_not_called()
        report = json.loads((self.base / "summary.json").read_bytes())
        self.assertEqual(report["scheduledCases"], ["TC-02"])
        self.assertEqual(report["enabledCases"], self.ids)
        self.assertEqual(report["executionMode"], "script")
        self.assertEqual(report["mode"], "check")
        self.assertTrue(report["trial"])
        self.assertEqual(report["cases"]["TC-04"]["status"], "incomplete")
        for name in set(self.ids) - {"TC-04"}:
            self.assertEqual(report["cases"][name]["status"], "ready")
        self.assertEqual(self.site.read_bytes(), self.initial)

    def test_external_suite_changes_daily_order_without_touching_installed_code(self):
        copy = self.base / "cases"
        shutil.copytree(ROOT / "testcases", copy)
        self.config["test_root"] = str(copy)
        self.site.write_text(json.dumps(self.config))
        manifest = copy / "kvclient/suite.yaml"
        original = plans.read(manifest)
        for n in range(1, len(self.ids)+1):
            original["enabled_cases"] = self.ids[:n]
            manifest.write_text(json.dumps(original))
            plan = self.preview()
            self.assertEqual(plan["scheduledCases"], self.ids[:n])
            self.assertFalse(plan["trial"])
            self.assertEqual(plan["errors"], {})
        self.assertEqual(plans.load(ROOT / "examples/nightly.json")["enabled_cases"], ["TC-02"])
        self.assertEqual(plans.rules()["wheel_required"], ["TC-01", "TC-02", "TC-05"])

    def test_trial_master_reads_one_disabled_case_and_the_preflight_port(self):
        for name in ("TC-03", "TC-04"):
            out = StringIO()
            with patch.object(sys, "argv", ["images.py", str(self.site), "--local-master", "--case", name]), \
                    patch.object(images, "prepare_case", return_value="sha256:"+"d"*64) as prepared, \
                    patch.object(images.subprocess, "run") as probe, redirect_stdout(out):
                self.assertEqual(images.main(), 0)
                self.assertEqual(prepared.call_args[0][1], name)
                probe.assert_called_once()
            self.assertEqual(out.getvalue().split(), ["sha256:"+"d"*64, "16119"])
        with patch.object(preflight.socket, "create_connection") as connect:
            preflight.master(self.mc)
            connect.assert_called_once_with(("127.0.0.1", 16119), timeout=5)
        self.assertEqual(self.site.read_bytes(), self.initial)
        self.assertEqual(self.preview()["enabledCases"], ["TC-02"])

    def test_invalid_local_master_is_rejected_without_docker(self):
        for args, addr in [([], "127.0.0.1:16119"), (["--case", "TC-02"], "127.0.0.1:16119"),
                           (["--case", "TC-04"], "external.example.org:16119"),
                           (["--case", "TC-03"], "127.0.0.1:65536"), (["--case", "TC-99"], "127.0.0.1:0")]:
            self.mc.write_text(json.dumps(dict(master_server_address=addr, local_buffer_size=1024)))
            with patch.object(sys, "argv", ["images.py", str(self.site), "--local-master", *args]), \
                    patch.object(images.subprocess, "run") as probe, redirect_stderr(StringIO()), \
                    self.assertRaises(SystemExit):
                images.main()
            probe.assert_not_called()
