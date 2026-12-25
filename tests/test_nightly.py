from contextlib import redirect_stdout
import hashlib
import io
import json
import os
import sys
import socket
import ssl
from urllib.error import URLError
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/daily"))
import nightly
import preflight
import images
import releases
import retention
import audit
import tc02_acceptance as acceptance
import service_review
import batch_view
import tc02_site
import w8a8_fixture
from case_config import engine_args
from evidence import service_context
import download
import delivery
import promotion
from criteria import required_checks
import reference_data

ROOT = Path(__file__).resolve().parents[1]


class Nightly(unittest.TestCase):
    def setUp(self):
        for fn, value in (("system", "Linux"), ("machine", "aarch64")):
            host = patch("scheduler_evidence.platform." + fn, return_value=value)
            host.start()
            self.addCleanup(host.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "batch.fixture"
        self.folder.mkdir()
        self.path = self.root / "nightly.json"
        cfg = json.loads((ROOT / "tests/fixtures/nightly-v1.json").read_text())
        # Historical configurations without a rollout list must still run all five cases.
        self.assertEqual(cfg.pop("enabled_cases"), ["TC-02"])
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
        self.hardware = dict(cardModels={str(i): "910B3" for i in range(8)},
                             freeHBMmb={str(i): 60000 for i in range(8)},
                             totalHBMmb={str(i): 65536 for i in range(8)}, exclusive=True,
                             devicePids={str(i): [] for i in range(8)})
        self.resources = dict(image=cfg["images"]["vllm"], **self.hardware)
        self.release_patch = patch.object(preflight, "release_state",
                                          return_value={"status": "observed", "containerRemoved": True, **self.hardware})
        self.release = self.release_patch.start()
        self.addCleanup(self.release_patch.stop)
        package = io.BytesIO()
        with ZipFile(package, "w") as wheel:
            for lib in sorted(download.LIBRARIES):
                wheel.writestr("ucm/" + lib, b"test")
        self.wheel_bytes = package.getvalue()
        self.manifest = dict(version="0.1.0rc6", runtime="ascend", backend="FAKE",
                             source_sha="a"*40, sha256=hashlib.sha256(self.wheel_bytes).hexdigest(),
                             filename="uc_manager_kvclient_fake-0.1.0rc6-cp312-cp312-linux_aarch64.whl")
        self.wheel = dict(self.manifest, base=releases.release_base("wheel", self.manifest["version"]),
                          lock=hashlib.sha256(json.dumps(self.manifest).encode()).hexdigest())
        self.plugin_bytes = b"test plugin"
        self.plugin = dict(version="0.1.0rc2", runtime="ascend", backend="FAKE", platform="linux_aarch64",
                           source_sha=self.wheel["source_sha"], mooncake_sha=self.item["mooncake_sha"],
                           filename="kvclient-mooncake-0.1.0rc2-linux-aarch64.tar.gz",
                           sha256=hashlib.sha256(self.plugin_bytes).hexdigest())
        self.plugin_raw = json.dumps(self.plugin).encode()
        self.item.update(self.plugin, base=releases.release_base("mooncake", self.plugin["version"]),
                         lock=hashlib.sha256(self.plugin_raw).hexdigest())
        remote = patch.object(download, "fetch", side_effect=self.fetch)
        self.fetcher = remote.start()
        self.addCleanup(remote.stop)
        self.plan = dict(source="a"*40, candidates=dict(wheel=self.wheel, mooncake=self.item),
                         repositories={kind: dict(status="ready", phase="reuse", version=data["version"])
                                       for kind, data in (("wheel", self.wheel), ("mooncake", self.item))})

    def fetch(self, url, target=None, options=None, plugin=False):
        if target is None:
            return self.plugin_raw if url.endswith("/mooncake-result.json") else json.dumps(self.manifest).encode()
        payload = self.plugin_bytes if plugin else self.wheel_bytes
        target.write_bytes(payload)
        return hashlib.sha256(payload).hexdigest()

    def test_mirror_multigroup_uses_one_index_and_no_github_or_rc(self):
        origin = "https://artifacts.example.org/ci"
        self.env["UCM_CANDIDATE_MIRROR"] = origin
        index = dict(source_sha="a"*40, artifacts={
            kind: dict(version=item["version"], manifest_sha256=item["lock"])
            for kind, item in self.plan["candidates"].items()})

        def read(url, **kwargs):
            self.assertTrue(url.startswith(origin + "/"))
            return json.dumps(index).encode() if url.endswith("/latest.json") else self.fetch(url, **kwargs)

        with (patch.object(nightly.artifact_mirror, "read", side_effect=read) as fetch,
              patch.object(delivery, "resolve", side_effect=AssertionError("unexpected GitHub access")),
              patch.object(promotion, "evaluate", side_effect=AssertionError("unexpected RC")),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake) as launch):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 0)
        report = nightly.document(self.folder / "summary.json")
        self.assertEqual(sum(c.args[0].endswith("/latest.json") for c in fetch.call_args_list), 1)
        self.assertEqual(launch.call_count, 5)
        self.assertEqual(report["artifactProvider"], "mirror")
        self.assertEqual(report["rc"]["reason"], "read-only-provider")
        self.assertEqual(nightly.execution_archive.verify(self.folder, report), "verified")

    def test_bad_mirror_plugin_still_tests_wheel(self):
        self.env["UCM_CANDIDATE_MIRROR"] = "https://store.local/ci"
        index = dict(source_sha="a"*40, artifacts={
            "wheel": dict(version=self.wheel["version"], manifest_sha256=self.wheel["lock"]),
            "mooncake": dict(version=self.item["version"], manifest_sha256="0"*64)})

        def read(url, **kwargs):
            return json.dumps(index).encode() if url.endswith("/latest.json") else self.fetch(url, **kwargs)

        with (patch.object(nightly.artifact_mirror, "read", side_effect=read),
              patch.object(delivery, "resolve", side_effect=AssertionError("unexpected fallback")),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake) as launch):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
        report = nightly.document(self.folder / "summary.json")
        self.assertEqual(launch.call_count, 3)
        self.assertEqual(report["repositories"]["mooncake"]["status"], "incomplete")
        self.assertEqual(report["cases"]["TC-03"]["phase"], "release-mirror")
        self.assertEqual(report["cases"]["TC-02"]["status"], "passed")

    def test_notifier_configuration_is_independent_of_running_cases(self):
        self.script_mode()
        self.enable(["TC-02"])
        self.env.update(UCM_NOTIFY_WHEN="always")
        self.assertTrue(any("TOKEN" in item for item in nightly.environment_issues(self.env, mode="script")))
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake)):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 0)
        with patch.object(nightly.subprocess, "run", return_value=Mock(returncode=1)):
            self.assertEqual(nightly.finish_delivery(self.folder, 0, self.env), 2)
        report = nightly.document(self.folder / "summary.json")
        self.assertEqual(report["caseStatus"], "passed")
        self.assertEqual(report["archiveStatus"], "written")
        self.assertEqual(report["notification"]["state"], "unknown")
        self.assertEqual(report["serviceExitCode"], 2)

    def test_archive_failure_keeps_case_verdict_and_blocks_gate(self):
        def save(path, data):
            if path.name == "execution.json":
                raise OSError("archive full")
            original_save(path, data)

        original_save = nightly.save
        with (patch.object(nightly, "save", side_effect=save),
              patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake),
              patch.object(promotion, "evaluate") as gate):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
        gate.assert_not_called()
        report = nightly.document(self.folder / "summary.json")
        self.assertEqual((report["caseStatus"], report["archiveStatus"], report["phase"]),
                         ("passed", "incomplete", "archive"))

    def test_tampered_execution_archive_cannot_be_accepted(self):
        report, seen = self.acceptance_fixture()
        (self.folder / "execution.json").write_text("{}")
        with patch.object(acceptance, "journal_matches", return_value=True):
            state = acceptance.check(self.root, self.path, seen)
        self.assertEqual(state["caseStatus"], "passed")
        self.assertEqual(state["archiveStatus"], "incomplete")
        self.assertEqual(state["reason"], "execution-archive-incomplete")
        self.assertEqual(state["status"], "incomplete")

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
            self.assertEqual(images.image_metadata(image, source), record)
            pull.assert_not_called()
        with patch.object(preflight.subprocess, "check_output", side_effect=[missing, raw]), patch.object(
                preflight.subprocess, "run") as pull:
            self.assertEqual(images.image_metadata(image, source), record)
            pull.assert_called_once_with(["docker", "pull", source], timeout=1800, check=True, stdout=sys.stderr)
        with patch.object(preflight.subprocess, "check_output", side_effect=missing), patch.object(
                preflight.subprocess, "run") as pull:
            for bad in (None, "engine:latest", "host/repo:tag", "https://user:pass@host/repo"):
                with self.assertRaises(ValueError):
                    images.image_metadata(image, bad)
            pull.assert_not_called()
        with (patch.object(preflight.subprocess, "check_output", side_effect=[missing, raw]),
              patch.object(preflight.subprocess, "run"), self.assertRaisesRegex(ValueError, "ARM64")):
            images.image_metadata("sha256:" + "c"*64, source)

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

    def test_fresh_deployment_requires_fixed_tools_and_w8a8_and_preserves_existing_config(self):
        path = self.folder / "nightly.json"
        image = "sha256:" + "8"*64
        w8a8_fixture.metadata(self.root)
        with self.assertRaisesRegex(ValueError, "weights"):
            tc02_site.init_tc02(path, image, str(self.root))
        (self.root / "weights.safetensors").write_bytes(w8a8_fixture.shard())
        with self.assertRaisesRegex(ValueError, "complete local"):
            tc02_site.init_tc02(path, "untrusted:latest", str(self.root))
        self.assertFalse(path.exists())
        info = {"Config": {"Labels": {"kvclient.daily.node": "v24.22.3", "kvclient.daily.dsh": "0.2.2-rc.1"}}}
        with (patch.object(images, "image_metadata", return_value=info),
              patch.object(images, "dependencies") as probe):
            tc02_site.init_tc02(path, image, str(self.root))
            probe.assert_called_once()
        site = json.loads(path.read_text())
        self.assertEqual(site["mode"], "script")
        self.assertNotIn("cases", site)
        self.assertNotIn("enabled_cases", site)
        config = nightly.plans.load(path)
        self.assertEqual(config["enabled_cases"], nightly.plans.read(
            ROOT / "testcases/kvclient/suite.yaml")["enabled_cases"])
        self.assertIn("TC-02", config["cases"])
        self.assertEqual(config["images"]["minimax"], image)
        self.assertEqual(config["cases"]["TC-02"]["model"], str(self.root))
        with self.assertRaisesRegex(ValueError, "untouched"):
            tc02_site.init_tc02(path, "sha256:" + "9"*64, str(self.root))
        self.assertEqual(json.loads(path.read_text()), site)

    def test_tc02_dsh_unavailable_never_switches_to_script(self):
        self.enable(["TC-02"])
        del self.env["UCM_DSH_API_KEY"]
        with patch.object(nightly.subprocess, "run") as cli:
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
            cli.assert_not_called()
        summary = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual(list(summary["cases"]), ["TC-02"])
        self.assertEqual(summary["mode"], "dsh")
        self.assertEqual(summary["status"], "incomplete")
        self.assertIn("UCM_DSH_API_KEY", summary["error"])

    @staticmethod
    def decisions(folder, workflow=None, *, mode="dsh"):
        workflow = workflow or json.loads((ROOT / "workflows/daily-wheel.json").read_text())
        nightly.save(folder / "manifest.json", dict(mode=mode, runId=folder.name,
                     config={"adapter": "process", "dsh": {"maxDecisions": 16}}, workflow=workflow))
        steps = {}
        for i, spec in enumerate(workflow):
            name = spec["id"]
            steps[name] = dict(state="succeeded", exitCode=0)
            nightly.save(folder / (name + ".json"), steps[name])
            nightly.save(folder / f"decision-{i}.json", dict(action="run", step=name))
        if mode == "dsh":
            nightly.save(folder / f"decision-{len(workflow)}.json", dict(action="tail", step="readback"))
            nightly.save(folder / f"decision-{len(workflow)+1}.json", dict(action="finish"))
            for path in folder.glob("decision-*.json"):
                path.with_suffix(".log").write_bytes(path.read_bytes())
        else:
            nightly.save(folder / f"decision-{len(workflow)}.json", dict(action="finish"))
        nightly.save(folder / "result.json", dict(runId=folder.name, steps=steps, cleanup={"status": "clean"},
                     interrupted=False, violations=[], orchestratorError=None, exitCode=0, status="passed"))

    @staticmethod
    def write_model(case, directory, variant):
        model = dict(model_type=case["model_type"])
        shape = case.get("checkpoint", {})
        if "hidden_size" in shape:
            text = dict(num_hidden_layers=shape["num_hidden_layers"], hidden_size=shape["hidden_size"])
            if "text_model_type" in shape:
                model["text_config"] = dict(text, model_type=shape["text_model_type"])
            else:
                model.update(text)
        if variant == "fp8" or case.get("quantization") == "deepseek_v4_fp8" or case.get("weight_format") == "deepseek_fp8":
            model.update(quantization_config=dict(quant_method="fp8"))
        if case.get("weight_format") in {"w8a8_mxfp8", "modelslim"}:
            method = "W8A8_MXFP8" if case["weight_format"] == "w8a8_mxfp8" else "W8A8_DYNAMIC"
            nightly.save(directory / "quant_model_description.json",
                         {"model_quant_type": method, "layers.0.w.weight": method, "final.weight": "FLOAT"})
        if variant == "w8a8":
            w8a8_fixture.metadata(directory)
        else:
            nightly.save(directory / "config.json", model)

    def fake(self, cmd, env):
        mode = getattr(self, "expected_mode", "dsh")
        self.assertEqual(cmd[-1], mode)
        self.assertEqual(env["UCM_BATCH_MODE"], mode)
        if mode == "script":
            self.assertFalse(any(key.startswith("UCM_DSH_") for key in env))
        name = env["UCM_DAILY_CASE"]
        case = nightly.plans.read(Path(env["UCM_CASE_PLAN"]))
        self.assertEqual(case["id"], name)
        kind = "mooncake" if case["connector"] == "mooncake" else "wheel"
        self.assertEqual(env["UCM_RELEASE_LOCK"], self.plan["candidates"][kind]["lock"])
        self.assertNotIn("UCM_BUILD_TOKEN_FILE", env)
        self.assertNotIn("UCM_RC_TOKEN_FILE", env)
        run = "a" * 35 + name[-1]
        directory = Path(env["UCM_DAILY_ARCHIVE"]) if Path(env["UCM_SESSION_INDEX"]).parent.name == "indices" else self.root
        session = directory / (("daily-dsh." if mode == "dsh" else "daily.") + "0000000" + name[-1])
        (session / run / "output").mkdir(parents=True)
        self.decisions(session / run, case["workflow"], mode=mode)
        Path(env["UCM_SESSION_INDEX"]).write_text(str(session))
        (session / "run-id").write_text(run)
        (session / "exit-code").write_text("0")
        (session / "mode").write_text(mode)
        (session / "image-id.txt").write_text(env["UCM_DAILY_IMAGE"])
        (session / "physical-npus.txt").write_text(env["UCM_TEST_NPU"])
        (session / "framework-commit.txt").write_text("d"*40)
        output = session / run / "output"
        with patch.object(download, "fetch", side_effect=AssertionError("container re-downloaded package")):
            download.download(env["UCM_DAILY_" + kind.upper() + "_BASE"], output,
                              plugin=kind == "mooncake", expected_source=env["UCM_DAILY_SDK_SHA"],
                              expected_mc=env.get("UCM_DAILY_MC_SHA"), lock=env["UCM_RELEASE_LOCK"],
                              staged=env["UCM_STAGED_CANDIDATE"])
        for task in ("write", "readback"):
            checks = dict.fromkeys(required_checks(name, task, case), True)
            (output / task).mkdir()
            folder = output / task
            nightly.save(folder / "test-report.json", dict(case_id=name, checks=checks, stepId=task,
                         writeStep="write", checked=len(checks), passed=len(checks), failed=0, skipped=0))
            prompt = case["prompt"]
            nightly.save(folder / "request.json", reference_data.payload(case, prompt))
            nightly.save(folder / "response-1.json", {"choices": [{"message": {
                "content": prompt["accepted_answers"][0]}}]})
            observed = {"checks": checks}
            evidence = {"objects": ["cached.bin"]}
            if case.get("transfer_mode") == "layerwise_ranges":
                import cache_evidence
                import mooncake_fixture
                raw = mooncake_fixture.ranges(task == "write")
                (output / (task + "-engine.log")).write_bytes(raw.encode())
                evidence.update(callbacks=cache_evidence.range_events(raw), engine_log_span=[0, len(raw.encode())])
                observed.update(metrics={cache_evidence.EXTERNAL: 3})
            elif case.get("weight_format") and case.get("transfer_mode") == "direct_prefetch":
                evidence["callbacks"] = ["prefetch-save" if task == "write" else "prefetch-load"]
            elif case.get("weight_format") and case.get("transfer_mode") == "direct_batch_write_layer_load":
                layers = case["checkpoint"]["num_hidden_layers"]
                evidence["callbacks"] = ["direct-save"] if task == "write" else [
                    f"direct-load:{rank}:{layers}:{layer}"
                    for rank in range(case["tensor_parallel_size"]) for layer in range(layers)]
            nightly.save(folder / "io.json", evidence)
            nightly.save(folder / "observations.json", observed)
        self.write_model(case, Path(env["UCM_MODEL"]), env["UCM_DAILY_MODEL_VARIANT"])
        profile = nightly.resolve_case(name, env["UCM_MODEL"], env["UCM_TEST_NPU"],
                                       variant=env["UCM_DAILY_MODEL_VARIANT"], profile=case)
        profile["model_path"] = "/models/daily"
        nightly.save(session / "case.json", profile)
        if profile.get("transfer_mode") == "direct_prefetch":
            import plugin
            plugin.install(output)
        for engine in ("write-engine", "readback-engine"):
            argv = (engine_args(profile) if profile["engine"] == "vllm_ascend" else
                    ["--tp-size", str(profile["tensor_parallel_size"]), *nightly.npu_policy.arguments(profile)])
            if profile.get("transfer_mode") == "layerwise_ranges":
                import connector_adapters
                argv += connector_adapters.vllm_transfer(profile, output, {}, {})
            if profile.get("transfer_mode") == "direct_prefetch":
                import launch_case
                linker_env = dict(MC_EXTERNAL_STORE_PLUGIN=str(output / "runtime/plugin" / plugin.PLUGIN),
                                  UCM_MOONCAKE_CONFIG=env["UCM_MOONCAKE_CONFIG"])
                argv = launch_case.command(profile, output, "18081", {}, linker_env)
            if "kv_ns_ids" in profile or (profile["connector"] == "ucm" and profile.get("weight_format")):
                import fake_store
                import launch_case
                transfer = fake_store.prepare(ROOT / "tasks/daily/fake.yaml", output / (engine + "-ucm.yaml"),
                                              session / "case.json", str(output / "cache"))
                argv = launch_case.command(profile, output, "18081", transfer, {})
            nightly.save(output / (engine + "-argv.json"), argv)
        nightly.save(session / "daily-result.json", dict(runId=run, mode=mode, exitCode=0,
                                                         status="passed", phase="passed"))
        return Mock(returncode=0)

    def simulate(self, check=False, effects=None):
        if effects and not check:
            # Local preflight runs before selecting releases and again just before each real case.
            effects = [*effects, *(r for r in effects if isinstance(r, dict))]
        with patch.object(delivery, "resolve", return_value=self.plan), patch.object(
                preflight, "inspect", side_effect=effects, return_value=self.resources), patch.object(
                nightly.subprocess, "run", side_effect=self.fake) as run:
            rc = nightly.batch(self.path, self.folder, self.env, check)
            self.assertEqual(run.call_count, 0 if check else (4 if effects else 5))
        text = (self.folder / "summary.json").read_text()
        self.assertNotIn("private-key", text)
        return rc, json.loads(text)

    def script_mode(self):
        self.expected_mode = "script"
        self.env = {k: v for k, v in self.env.items() if not k.startswith("UCM_DSH_")}
        nightly.save(self.path, dict(nightly.document(self.path), mode="script"))

    def test_script_all_cases_skip_gateway_and_never_publish(self):
        self.script_mode()
        self.env.update(UCM_DSH_API_KEY="private-key", UCM_DSH_UPSTREAM="bad", UCM_RC_PUBLISH="1")
        with patch.object(promotion, "evaluate", side_effect=AssertionError("no RC")):
            code, report = self.simulate()
        self.assertEqual((code, report["mode"], report["status"]), (0, "script", "passed"))
        self.assertEqual(report["rc"]["status"], "not-applicable")
        self.assertTrue(all(item["actionCount"] == 7 and "decisionCount" not in item
                            for item in report["cases"].values()))
        self.assertEqual(promotion.evaluate(self.folder, dict(report, phase="rc-gate"), self.env)["status"], "blocked")

    def test_script_verifies_business_and_controller_evidence_independently(self):
        self.script_mode()
        report, seen = self.acceptance_fixture()
        row = report["cases"]["TC-02"]
        run = Path(row["session"]) / row["runId"]
        for folder in (self.folder, self.root / "batch.drill"):
            (folder / "mode").unlink()  # notification receipts never depend on the controller
        with patch.object(acceptance, "journal_matches", return_value=True):
            self.assertEqual(acceptance.check(self.root, self.path, seen)["status"], "passed")
            for path, invalid in ((run / "decision-0.json", {"action": "finish"}),
                                  (run / "output/write/test-report.json", {}),
                                  (run / "manifest.json", dict(nightly.document(run / "manifest.json"), mode="dsh"))):
                original = path.read_bytes()
                nightly.save(path, invalid)
                self.assertEqual(acceptance.check(self.root, self.path, seen)["status"], "incomplete")
                path.write_bytes(original)
            nightly.save(self.path, dict(nightly.document(self.path), mode="dsh"))
            self.assertEqual(acceptance.check(self.root, self.path, seen)["status"], "incomplete")

    def test_disabled_notification_drill_precedes_verified_service_but_not_formal_acceptance(self):
        self.script_mode()
        self.enable(["TC-02"])
        earlier = self.root / "batch.no_notify"
        earlier.mkdir()
        before = time.time()
        drill_env = dict(self.env, INVOCATION_ID="c"*32, UCM_NOTIFY_WHEN="off", UCM_DAILY_DRILL="1")
        with (patch.object(nightly.trial_budget, "apply", side_effect=AssertionError("queried NPU")),
              patch.object(delivery, "resolve", side_effect=AssertionError("network")),
              patch.object(nightly.subprocess, "run", side_effect=AssertionError("notification or Docker"))):
            self.assertEqual(nightly.batch(self.path, earlier, drill_env), 2)
            self.assertEqual(nightly.finish_delivery(earlier, 2, drill_env), 2)
        drill = nightly.document(earlier / "summary.json")
        nightly.save(earlier / "summary.json", drill)
        with patch.object(service_review.scheduler, "journal_matches", return_value=True):
            rows = acceptance.history(self.root, include_trials=True)
            result = service_review.check_drill(rows, self.path, before)
            self.assertEqual(result["drill"], "expected-failure-confirmed")
            self.assertEqual(acceptance.check_drill(self.root, self.path, before)["drill"], "incomplete")
            self.assertEqual(service_review.check_drill(rows, self.path, time.time())["drill"], "incomplete")
            report, _ = self.acceptance_fixture()
            review = batch_view.review(self.folder, report)
            self.assertEqual(review["status"], "verified")
            self.assertEqual(review["runs"]["TC-02"]["version"], self.wheel["version"])
            rows = [(report["started"], self.folder, report), (drill["started"], earlier, drill)]
            inspect = lambda: service_review.inspect(self.folder, report, review, rows)
            self.assertEqual(inspect()["localRecovery"], "confirmed")
            self.assertTrue(inspect()["timerJournal"])
            report["host"].pop("triggerUnit")
            self.assertFalse(inspect()["timerJournal"])
            self.assertEqual(inspect()["result"], "passed")
            rows.insert(1, (before, self.folder, {}))
            self.assertEqual(inspect()["localRecovery"], "unconfirmed")
            rows.pop(1)
            drill["host"]["invocationId"] = report["host"]["invocationId"]
            self.assertEqual(inspect()["localRecovery"], "unconfirmed")
            review["functionalEvidence"] = []
            self.assertEqual(inspect()["result"], "unconfirmed")

    def test_service_report_requires_matching_journal_batch_and_invocation(self):
        """Exercise the report entry and the actual journal parser with two distinct units."""
        self.script_mode()
        self.enable(["TC-02"])
        drill = self.root / "batch.local"
        drill.mkdir()
        env = dict(self.env, UCM_DAILY_DRILL="1", INVOCATION_ID="c"*32, UCM_NOTIFY_WHEN="off")
        self.assertEqual(nightly.batch(self.path, drill, env), 2)
        self.assertEqual(nightly.finish_delivery(drill, 2, env), 2)
        failed = nightly.document(drill / "summary.json")
        nightly.save(drill / "summary.json", failed)
        report, _ = self.acceptance_fixture()
        scheduler = service_review.scheduler
        logs = {(scheduler.DRILL, "c"*32): drill, (scheduler.SERVICE, "a"*32): self.folder}

        def journal(cmd, **kwargs):
            self.assertEqual(cmd[0], "journalctl")
            fields = dict(v.split("=", 1) for v in cmd if v.startswith("_SYSTEMD_"))
            folder = logs[fields["_SYSTEMD_UNIT"], fields["_SYSTEMD_INVOCATION_ID"]]
            return f"BATCH_REPORT={folder / 'summary.json'}\n"

        def review(expected):
            output = io.StringIO()
            args = Mock(action="report", batch=self.folder.name, verify=True, service=True)
            with patch.object(scheduler.subprocess, "check_output", side_effect=journal), redirect_stdout(output):
                self.assertEqual(batch_view.show(args, self.root), expected)
            result = json.loads(output.getvalue())
            self.assertEqual(result["status"], "verified")
            return result["service"]

        service = review(0)
        self.assertTrue(service["timerJournal"])
        self.assertEqual(service["localRecovery"], "confirmed")
        report["host"].pop("triggerUnit")
        self.assertEqual(nightly.execution_archive.verify(self.folder, report), "incomplete")
        self.assertTrue(nightly.execution_archive.record(self.folder, report, nightly.save))
        nightly.save(self.folder / "summary.json", report)
        self.assertFalse(review(0)["timerJournal"])
        logs[scheduler.DRILL, "c"*32] = self.folder
        self.assertEqual(review(0)["localRecovery"], "unconfirmed")
        logs[scheduler.SERVICE, "a"*32] = drill
        self.assertEqual(review(2), dict(result="unconfirmed", serviceJournal=False, timerJournal=False,
                                         localRecovery="unconfirmed"))

    def test_replay_drill_does_not_claim_formal_acceptance_or_select_a_new_revision(self):
        self.script_mode()
        self.enable(["TC-02"])
        env = dict(self.env, UCM_DAILY_DRILL="1", UCM_NOTIFY_WHEN="off", INVOCATION_ID="c"*32,
                   UCM_DAILY_REPLAY_WHEEL="0.1.0rc16", UCM_DAILY_WHEEL_MANIFEST_SHA256="1"*64)
        self.assertEqual(nightly.batch(self.path, self.folder, env), 2)
        nightly.finish_delivery(self.folder, 2, env)
        report = nightly.document(self.folder / "summary.json")
        nightly.save(self.folder / "summary.json", report)
        self.assertEqual(acceptance.history(self.root), [])
        rows = acceptance.history(self.root, include_trials=True)
        with patch.object(service_review.scheduler, "journal_matches", return_value=False):
            self.assertFalse(service_review.drill_matches(self.folder, report))
        with patch.object(service_review.scheduler, "journal_matches", return_value=True):
            self.assertEqual(service_review.check_drill(rows, self.path, 1)["drill"], "expected-failure-confirmed")
            report["notification"]["state"] = "unknown"
            self.assertFalse(service_review.drill_matches(self.folder, report))

    def test_script_drill_stops_before_any_side_effect(self):
        self.script_mode()
        with (patch.object(delivery, "resolve") as lookup, patch.object(preflight, "inspect") as inspect,
              patch.object(nightly.subprocess, "run") as cli):
            self.assertEqual(nightly.batch(self.path, self.folder, dict(self.env, UCM_DAILY_DRILL="1")), 2)
            report = nightly.document(self.folder / "summary.json")
            self.assertEqual((report["mode"], report["drill"], report["phase"]), ("script", "preflight", "configuration"))
            lookup.assert_not_called()
            inspect.assert_not_called()
            cli.assert_not_called()

    def test_script_check_probes_only_the_enabled_notifier(self):
        self.script_mode()
        self.enable(["TC-02"])
        self.env.update(UCM_NOTIFY_WHEN="always", UCM_XIAOLUBAN_RECEIVER="user", UCM_XIAOLUBAN_TOKEN="token")
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.host_paths, "getproxies", return_value={}),
              patch.object(nightly.host_paths, "connect") as probe):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env, True, probe_connections=True), 0)
            probe.assert_called_once_with(nightly.host_paths.XIAOLUBAN, None)
        self.assertEqual(nightly.document(self.folder / "summary.json")["executionMode"], "script")

    def test_script_off_ignores_unreachable_notifier_and_stale_credentials(self):
        self.script_mode()
        self.enable(["TC-02"])
        self.env.update(UCM_NOTIFY_WHEN="off", UCM_XIAOLUBAN_TOKEN="private-key")
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.host_paths, "connect") as connect,
              patch.object(nightly.subprocess, "run") as send):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env, True, probe_connections=True), 0)
            for code in (0, 1, 2):
                self.assertEqual(nightly.finish_delivery(self.folder, code, self.env), code)
                self.assertEqual(nightly.document(self.folder / "summary.json")["notification"]["state"], "disabled")
            connect.assert_not_called()
            send.assert_not_called()

    def test_missing_plugin_pin_only_blocks_plugin_cases(self):
        self.script_mode()
        self.env.update(UCM_DAILY_INSECURE_DOWNLOADS="1", UCM_DAILY_WHEEL_MANIFEST_SHA256=self.wheel["lock"])
        wheel_only = dict(source=self.wheel["source_sha"], candidates={"wheel": self.wheel},
                          repositories={"wheel": dict(status="ready", phase="reuse")})
        with (patch.object(delivery, "resolve", return_value=wheel_only) as resolve,
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake) as launch):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
        self.assertEqual(resolve.call_args.args[0], {"wheel"})
        self.assertEqual(launch.call_count, 3)
        report = nightly.document(self.folder / "summary.json")
        self.assertEqual(report["cases"]["TC-02"]["status"], "passed")
        for name in ("TC-03", "TC-04"):
            self.assertIn("UCM_DAILY_MOONCAKE_MANIFEST_SHA256", report["cases"][name]["error"])
        self.assertEqual(report["rc"]["reason"], "download-tls-exception")

    def test_pinned_public_downloads_only_on_host_for_both_kinds(self):
        self.script_mode()
        self.env.update(UCM_DAILY_INSECURE_DOWNLOADS="1", UCM_DAILY_WHEEL_MANIFEST_SHA256=self.wheel["lock"],
                        UCM_DAILY_MOONCAKE_MANIFEST_SHA256=self.item["lock"],
                        HTTPS_PROXY="http://private-key@proxy.invalid", http_proxy="http://proxy.invalid",
                        UCM_XIAOLUBAN_TOKEN="private-key")
        with (patch.object(delivery, "resolve", return_value=self.plan) as resolve,
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake) as launch,
              patch.object(promotion, "evaluate", side_effect=AssertionError("no RC"))):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 0)
        self.assertIs(resolve.call_args.kwargs["get"], nightly.public_downloads.public_get)
        self.assertEqual(launch.call_count, 5)
        for call in launch.call_args_list:
            self.assertFalse(set(call.kwargs["env"]) & {"UCM_DAILY_INSECURE_DOWNLOADS", "UCM_XIAOLUBAN_TOKEN",
                             "UCM_DAILY_WHEEL_MANIFEST_SHA256", "UCM_DAILY_MOONCAKE_MANIFEST_SHA256",
                             "HTTPS_PROXY", "http_proxy"})
        self.assertEqual(self.fetcher.call_count, 4)
        for call in self.fetcher.call_args_list:
            self.assertEqual(call.kwargs["options"]["context"].verify_mode, ssl.CERT_NONE)
        report = nightly.document(self.folder / "summary.json")
        self.assertIs(report["downloadTlsVerified"], False)
        self.assertEqual(report["rc"]["reason"], "download-tls-exception")
        self.assertNotIn("private-key", json.dumps(report))

    def test_candidate_pin_mismatch_never_downloads_or_runs_and_explains_recovery(self):
        self.script_mode()
        self.enable(["TC-02"])
        self.env.update(UCM_DAILY_INSECURE_DOWNLOADS="1", UCM_DAILY_WHEEL_MANIFEST_SHA256="0"*64)
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run") as run):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
            run.assert_not_called()
            self.fetcher.assert_not_called()
        item = nightly.document(self.folder / "summary.json")["cases"]["TC-02"]
        self.assertEqual(item["phase"], "release-manifest")
        self.assertIn("UCM_DAILY_WHEEL_MANIFEST_SHA256", item["error"])
        with patch.object(sys, "stderr", new_callable=io.StringIO) as err:
            nightly.print_issues(nightly.document(self.folder / "summary.json"))
        self.assertIn("UCM_DAILY_WHEEL_MANIFEST_SHA256", err.getvalue())

    def test_public_metadata_transport_only_for_github_and_anonymous_reads(self):
        fetch = nightly.public_downloads.public_get
        for bad in ("http://api.github.com/a", "https://github.com.evil.invalid/b",
                    "https://user@github.com/c", "https://api.github.com/d?token=secret"):
            with self.assertRaises(ValueError):
                fetch(bad)
        self.fetcher.assert_not_called()
        records = [dict(ref="refs/heads/develop", object=dict(type="commit", sha="a"*40)),
                   [dict(ref="refs/tags/kvclient-ascend-0.1.0rc6")], self.manifest]
        self.fetcher.side_effect = [json.dumps(row).encode() for row in records]
        resolved = delivery.resolve(["wheel"], "", get=fetch)
        self.assertEqual(resolved["candidates"]["wheel"]["lock"], self.wheel["lock"])
        self.assertEqual(self.fetcher.call_count, 3)
        for call in self.fetcher.call_args_list:
            self.assertEqual(call.kwargs["options"]["context"].verify_mode, ssl.CERT_NONE)
        for kwargs in ({"credential": "path"}, {"auto": True}):
            with self.assertRaises(ValueError):
                delivery.resolve(["wheel"], "", get=fetch, **kwargs)

    def test_pinned_fetch_rejects_insecure_redirect(self):
        response = io.BytesIO(b"untrusted")
        response.url = "http://example.invalid/release"
        with (patch.object(download, "urlopen", return_value=response),
              self.assertRaisesRegex(ValueError, "HTTPS")):
            releases.fetch("https://github.com/release", options={"context": ssl._create_unverified_context()})

    def test_disabled_tls_blocks_writes_malformed_pin_and_global_exceptions(self):
        pd = nightly.public_downloads
        env = {pd.SWITCH: "1", pd.PINS["wheel"]: "a"*64}
        self.assertEqual(pd.settings({}, ["wheel"]), {})
        self.assertEqual(pd.settings(env, ["wheel"]), {"wheel": "a"*64})
        for change in ({"UCM_AUTO_BUILD": "1"}, {"UCM_RC_PUBLISH": "1"}, {pd.SWITCH: "true"},
                       {pd.PINS["wheel"]: "?"*64}, {"GIT_SSL_NO_VERIFY": "true"},
                       {"HARNESS_ALLOW_INSECURE_TLS": "1"}):
            with self.assertRaises(ValueError):
                pd.settings({**env, **change}, ["wheel"])
        with self.assertRaisesRegex(ValueError, pd.PINS["mooncake"]):
            pd.settings(env, ["wheel", "mooncake"])

    def test_diagnostic_distinguishes_service_dns_from_certificate_errors(self):
        for reason, hint in ((socket.gaierror(-2, "private-key"), "https_proxy"),
                             (ssl.SSLCertVerificationError(19, "private-key"), "UCM_CA_BUNDLE")):
            for formatter in (nightly.describe, delivery.problem):
                message = formatter(URLError(reason))
                self.assertIn(hint, message)
                self.assertIn("/etc/ucm-daily/daily.env", message)
                self.assertNotIn("private-key", message)

    def test_preflight_only(self):
        for field in ("UCM_BUILD_TOKEN_FILE", "UCM_RC_TOKEN_FILE"):
            path = self.root / field
            path.write_text("test-only")
            path.chmod(0o600)
            self.env[field] = str(path)
        self.env.update(UCM_AUTO_BUILD="1", UCM_RC_PUBLISH="1")
        with (patch.object(delivery, "resolve", return_value=self.plan) as plan,
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(promotion, "publish") as publish):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env, True), 0)
            self.assertIs(plan.call_args.kwargs["auto"], False)
            publish.assert_not_called()
        self.assertEqual(json.loads((self.folder / "summary.json").read_text())["status"], "ready")
        self.assertFalse((self.root / "last-selection.json").exists())

    def test_full_delivery_pipeline_with_in_memory_github_and_fake_devices(self):
        token = self.root / "release.token"
        token.write_text("test-only")
        token.chmod(0o600)
        self.env.update(UCM_AUTO_BUILD="1", UCM_RC_PUBLISH="1", UCM_RC_TOKEN_FILE=str(token))
        plugin = self.plugin
        uploaded = {}
        tag = self.wheel["base"].split("/")[-1]
        release = dict(id=123, tag_name=tag, name=tag, prerelease=True, draft=False, body="",
                       assets=[dict(name=self.wheel["filename"], state="uploaded",
                                    digest="sha256:"+self.wheel["sha256"]),
                               dict(name="wheel-result.json", state="uploaded", digest="sha256:"+self.wheel["lock"])])

        def upload(kind, version, source, interface, credential):
            data = plugin if kind == "mooncake" else self.manifest
            self.assertEqual((data["version"], data["source_sha"]), (version, source))
            if kind == "mooncake":
                self.assertEqual(interface, plugin["mooncake_sha"])
            uploaded[releases.release_base(kind, version) + "/" + kind + "-result.json"] = json.dumps(data).encode()

        def endpoint(request, timeout):
            self.assertEqual(request.get_header("Authorization"), "Bearer test-only")
            if request.get_method() == "PATCH":
                self.assertEqual(request.full_url, promotion.api_url()+"123")
                release.update(json.loads(request.data))
            else:
                self.assertEqual(request.full_url, promotion.api_url()+"tags/"+tag)
            return io.BytesIO(json.dumps(release).encode())

        old = {"wheel": "0.1.0rc5", "mooncake": "0.1.0rc1"}
        for kind, version in old.items():
            data = plugin if kind == "mooncake" else self.manifest
            url = releases.release_base(kind, version) + "/" + kind + "-result.json"
            uploaded[url] = json.dumps(dict(data, version=version, source_sha="c"*40,
                                             filename=data["filename"].replace(data["version"], version))).encode()
        with (patch.object(delivery.candidates, "develop", return_value=self.wheel["source_sha"]) as head,
              patch.object(delivery.candidates, "trigger", side_effect=upload) as builds,
              patch.object(releases, "tags", side_effect=lambda k, get=None: [releases.repository(k)[1]+old[k]]),
              patch.object(releases, "fetch", side_effect=uploaded.__getitem__),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake) as jobs,
              patch.object(promotion, "datetime") as clock,
              patch.object(promotion.urllib.request, "build_opener") as http):
            clock.fromtimestamp.return_value.isoweekday.return_value = 5
            http.return_value.open.side_effect = endpoint
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 0)
            head.assert_called_once()
            self.assertEqual((builds.call_count, jobs.call_count, http.return_value.open.call_count), (2, 5, 2))
        data = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual(data["rc"]["status"], "published")
        self.assertEqual(data["status"], "passed")
        self.assertEqual(data["source"], self.wheel["source_sha"])
        self.assertEqual(set(data["rc"]["verified"]), set(nightly.plans.rules()["wheel_required"]))
        self.assertIn("Weekly RC", release["name"])
        self.assertNotIn("test-only", json.dumps(data))
        self.assertNotIn(str(self.folder), release["body"])
        self.assertTrue(release["prerelease"])

    def test_missing_packages_still_check_resources_but_do_not_start(self):
        self.plan.update(candidates={}, repositories={
            k: dict(phase="build-required", error="missing") for k in self.choice})
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", side_effect=[ValueError("bad image")]+[self.resources]*4),
              patch.object(nightly.subprocess, "run") as docker):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env, True), 2)
            docker.assert_not_called()
        data = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual(data["cases"]["TC-01"]["resourceError"], "bad image")
        self.assertEqual(data["cases"]["TC-05"]["resources"], self.resources)
        self.assertNotIn("rc", data)

    def test_previous_selection_identifies_reuse_and_change_independently(self):
        nightly.track_selection(self.folder, self.plan)
        self.assertIsNone(self.plan["repositories"]["wheel"]["sameAsPrevious"])
        self.plan["candidates"]["mooncake"]["lock"] = "f"*64
        nightly.track_selection(self.folder, self.plan)
        self.assertTrue(self.plan["repositories"]["wheel"]["sameAsPrevious"])
        self.assertFalse(self.plan["repositories"]["mooncake"]["sameAsPrevious"])

    def test_plugin_failure_allows_wheel_gate_but_not_batch_pass(self):
        self.plan["candidates"].pop("mooncake")
        self.plan["repositories"]["mooncake"] = dict(phase="trigger", error="Failed build")
        self.env.update(UCM_AUTO_BUILD="1", UCM_RC_PUBLISH="1",
                        UCM_BUILD_TOKEN_FILE="build-only", UCM_RC_TOKEN_FILE="release-only")
        with (patch.object(delivery, "resolve", return_value=self.plan) as resolver,
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake) as jobs,
              patch.object(promotion, "datetime") as clock,
              patch.object(promotion, "publish", return_value="published") as publish):
            clock.fromtimestamp.return_value.isoweekday.return_value = 5
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
            self.assertTrue(resolver.call_args.kwargs["auto"])
            self.assertEqual(resolver.call_args.kwargs["credential"], "build-only")
            self.assertEqual([c.kwargs["env"]["UCM_DAILY_CASE"] for c in jobs.call_args_list],
                             list(nightly.plans.rules()["wheel_required"]))
            publish.assert_called_once_with(self.wheel, "release-only")
        report = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["rc"]["status"], "published")
        self.assertEqual(report["cases"]["TC-04"]["phase"], "release-trigger")

    def test_wheel_failure_leaves_two_plugin_cases(self):
        self.plan["candidates"].pop("wheel")
        self.plan["repositories"]["wheel"] = dict(phase="waiting", error="Timeout")
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake) as jobs):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
            self.assertEqual([c.kwargs["env"]["UCM_DAILY_CASE"] for c in jobs.call_args_list],
                             ["TC-03", "TC-04"])
        report = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual(report["rc"]["status"], "blocked")

    def test_bad_image_alias_and_killed_child_are_isolated(self):
        cfg = json.loads(self.path.read_text())
        cfg["cases"]["TC-01"]["image"] = "missing"
        nightly.save(self.path, cfg)
        def interrupted(cmd, env):
            if env["UCM_DAILY_CASE"] == "TC-03":
                return Mock(returncode=-9)
            return self.fake(cmd, env)
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=interrupted)):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
        report = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual(report["cases"]["TC-01"]["phase"], "configuration")
        self.assertEqual(report["cases"]["TC-03"]["processExit"], -9)
        self.assertEqual(report["cases"]["TC-05"]["status"], "passed")
        self.assertEqual(report["rc"]["status"], "blocked")

    def test_source_lookup_failure_starts_nothing(self):
        with (patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(delivery, "resolve", side_effect=ValueError("no source")) as select,
              patch.object(nightly.subprocess, "run") as jobs):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
            select.assert_called_once()
            jobs.assert_not_called()
        report = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual(len(report["cases"]), 5)
        self.assertTrue(all(c["status"] == "incomplete" for c in report["cases"].values()))

    def test_publish_failure_preserves_passed_cases(self):
        self.env["UCM_RC_PUBLISH"] = "1"
        with (patch.object(promotion, "datetime") as clock,
              patch.object(promotion, "publish", side_effect=TimeoutError())):
            clock.fromtimestamp.return_value.isoweekday.return_value = 5
            rc, report = self.simulate()
        self.assertEqual(rc, 2)
        self.assertEqual(report["caseStatus"], "passed")
        self.assertEqual(report["rc"]["status"], "error")

    def test_rc_rejects_changed_evidence_script_and_incomplete_batch(self):
        _, report = self.simulate()
        self.assertEqual(report["rc"]["status"], "eligible")
        report["phase"] = "rc-gate"
        entry = report["cases"]["TC-02"]
        session = Path(entry["session"])
        run = session / entry["runId"]
        output = run / "output"
        paths = [session / "image-id.txt", run / "decision-1.log", output / "wheel-result.json",
                 output / "ucm-commit.txt", output / "dist" / self.wheel["filename"],
                 output / "readback/test-report.json", output / "write/test-report.json",
                 session / "case.json", session / "daily-result.json"]
        with (patch.object(promotion, "datetime") as clock, patch.object(promotion, "publish") as publish):
            self.env["UCM_RC_PUBLISH"] = "1"
            clock.fromtimestamp.return_value.isoweekday.return_value = 2
            self.assertEqual(promotion.evaluate(self.folder, report, self.env)["reason"], "not-friday")
            clock.fromtimestamp.return_value.isoweekday.return_value = 5
            for path in paths:
                with self.subTest(path=path):
                    saved = path.read_bytes()
                    path.write_bytes(b"")
                    gate = promotion.evaluate(self.folder, report, self.env)
                    path.write_bytes(saved)
                    self.assertEqual(gate["status"], "blocked")
                    self.assertEqual(gate["checking"], "TC-02")
            for invalid in (dict(report, mode="check"), dict(report, mode="script"),
                            dict(report, configured=["TC-01", "TC-02", "TC-03", "TC-04"]),
                            dict(report, caseStatus="passed", cases={"TC-02":entry}),
                            dict(report, source="1"*40)):
                self.assertEqual(promotion.evaluate(self.folder, invalid, self.env)["status"], "blocked")
            publish.assert_not_called()

    def test_no_duplicate_release_on_retry_or_changed_remote_asset(self):
        tag = self.wheel["base"].split("/")[-1]
        remote = dict(id=42, tag_name=tag, name=tag, body="Release notes", draft=False, prerelease=True,
                      assets=[dict(name=self.wheel["filename"], state="uploaded", digest="sha256:"+self.wheel["sha256"]),
                              dict(name="wheel-result.json", state="uploaded", digest="sha256:"+self.wheel["lock"])])
        updates = []
        def endpoint(path, token, payload=None):
            self.assertEqual(token, "test-only")
            if payload:
                self.assertEqual(path, "42")
                updates.append(payload)
                remote.update(payload)
            else:
                self.assertEqual(path, "tags/"+tag)
            return remote
        with (patch.object(promotion, "_github", side_effect=endpoint),
              patch.object(promotion.candidates, "read_token", return_value="test-only"),
              patch.object(releases, "read", return_value=self.wheel) as lookup):
            self.assertEqual(promotion.publish(self.wheel, None), "published")
            self.assertEqual(promotion.publish(self.wheel, None), "already-published")
            self.assertEqual(len(updates), 1)
            self.assertEqual(set(updates[0]), {"name", "body", "prerelease"})
            self.assertTrue(remote["prerelease"])
            self.assertIn("Release notes", remote["body"])
            self.assertNotIn("test-only", remote["body"])
            remote["assets"][0]["digest"] = None
            with self.assertRaisesRegex(ValueError, "digest"):
                promotion.publish(self.wheel, None)
            lookup.return_value = dict(self.wheel, lock="0"*64)
            with self.assertRaisesRegex(ValueError, "manifest"):
                promotion.publish(self.wheel, None)
            self.assertEqual(len(updates), 1)

    def test_independent_failures(self):
        rc, report = self.simulate(effects=[self.resources, ValueError("busy"), *[self.resources]*3])
        self.assertEqual(rc, 2)
        self.assertEqual(report["cases"]["TC-02"]["error"], "busy")
        self.assertEqual(report["cases"]["TC-05"]["status"], "passed")

    def test_missing_report(self):
        with patch.object(delivery, "resolve", return_value=self.plan), patch.object(
                preflight, "inspect", return_value=self.resources), patch.object(nightly.subprocess, "run", return_value=Mock(returncode=0)):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)

    def test_batch_cannot_pass_subset(self):
        cfg = json.loads(self.path.read_text())
        del cfg["cases"]["TC-02"]
        nightly.save(self.path, cfg)
        rc, report = self.simulate(effects=[self.resources]*4)
        self.assertEqual(rc, 2)
        self.assertEqual(report["cases"]["TC-02"]["phase"], "configuration")
        self.assertEqual(report["cases"]["TC-05"]["status"], "passed")
        self.assertEqual(report["rc"]["status"], "blocked")

    def enable(self, names):
        cfg = json.loads(self.path.read_text())
        cfg["enabled_cases"] = names
        nightly.save(self.path, cfg)
        return cfg

    def test_systemd_context_never_treats_manual_service_as_timer(self):
        env = dict(INVOCATION_ID="a" * 32, UCM_DSH_API_KEY="secret", TRIGGER_UNIT="another.timer",
                   TRIGGER_TIMER_REALTIME_USEC="100")
        host = service_context(env)
        self.assertNotIn("secret", str(host))
        self.assertNotIn("triggerUnit", host)
        env["TRIGGER_UNIT"] = acceptance.TIMER
        self.assertEqual(service_context(env)["triggerTimeUs"], 100)
        env.pop("INVOCATION_ID")
        self.assertNotIn("triggerUnit", service_context(env))

    def test_release_check_is_read_only_and_scoped(self):
        self.release_patch.stop()
        row = dict(devices="1", min_free_hbm_mb=50000)
        info = "| 1 910B3 | OK |\n| 0 0000:C1 | 0 0 / 0 3414 / 65536 |\nNo running processes found in NPU 1"
        with (patch.object(preflight.subprocess, "check_output", side_effect=["", info]) as run,
              patch.object(preflight.time, "sleep")):
            self.assertEqual(preflight.release_state("a"*36, row)["cardModels"], {"1": "910B3"})
            self.assertEqual(run.call_args_list[0].args[0], ["docker", "ps", "-aq", "--filter",
                                                           "label=kvclient.daily.run=" + "a"*36])
        for answers, reason in ((["running"] * 3, "container-still-present"),
                                (["", ""] * 3, "cards-not-confirmed-idle")):
            with (patch.object(preflight.subprocess, "check_output", side_effect=answers),
                  patch.object(preflight.time, "sleep")):
                self.assertEqual(preflight.release_state("a"*36, row)["status"], reason)

    def test_manual_execution_requires_release_and_keeps_unrelated_cases_running(self):
        self.script_mode()
        self.release.side_effect = [{"status": "container-still-present"}] + [{"status": "observed", "containerRemoved": True}] * 4
        code, data = self.simulate()
        self.assertEqual(code, 2)
        first = data["cases"]["TC-01"]
        self.assertEqual((first["workflowStatus"], first["status"], first["phase"]),
                         ("passed", "incomplete", "resource-release"))
        self.assertEqual(data["cases"]["TC-05"]["status"], "passed")
        self.assertEqual(self.release.call_count, 5)

    def test_missing_publish_rules_preserve_case_execution_and_block_rc(self):
        self.expected_mode = "script"
        nightly.save(self.path, dict(version=2, mode="script", images={"minimax": "sha256:"+"a"*64},
                                     models={"MiniMax-M2.7": str(self.root)}))
        with (patch.object(nightly.plans, "POLICY", self.root / "missing.yml"),
              patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake) as run,
              patch.object(promotion, "publish") as publish):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
            run.assert_called_once()
            report = nightly.document(self.folder / "summary.json")
            self.assertEqual(report["caseStatus"], "passed", report["cases"])
            self.assertEqual(report["rc"]["reason"], "invalid-policy")
            self.assertIn("missing.yml", report["releasePolicyError"])
            self.assertEqual(nightly.execution_archive.verify(self.folder, report), "verified")
            self.assertEqual(promotion.evaluate(self.folder, report, self.env)["status"], "blocked")
            publish.assert_not_called()

    def test_dedicated_restart_must_use_same_memory_budget(self):
        self.expected_mode = "script"
        nightly.save(self.path, dict(version=2, mode="script", images={"minimax": "sha256:"+"a"*64},
                                     models={"MiniMax-M2.7": str(self.root)}))

        def change_restart(cmd, env):
            result = self.fake(cmd, env)
            run = nightly.progress.identify(Path(env["UCM_SESSION_INDEX"]), "script")
            self.assertEqual(env["HCCL_BUFFSIZE"], "512")
            nightly.save(run / "output/readback-engine-argv.json", ["--gpu-memory-utilization", "0.80"])
            return result

        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=change_restart)):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
        entry = nightly.document(self.folder / "summary.json")["cases"]["TC-02"]
        self.assertIn("readback-engine", entry["error"])
        self.assertEqual(entry["release"]["status"], "observed")
        self.assertEqual(entry["status"], "incomplete")

    def test_engine_failure_remains_visible_even_when_device_release_fails(self):
        self.script_mode()
        self.enable(["TC-02"])
        self.release.return_value = {"status": "cards-not-confirmed-idle"}

        def fail(cmd, env):
            self.fake(cmd, env)
            run = nightly.progress.identify(Path(env["UCM_SESSION_INDEX"]), "script")
            (run.parent / "exit-code").write_text("2")
            nightly.save(run.parent / "daily-result.json", dict(runId=run.name, mode="script", status="incomplete",
                                                                phase="start", exitCode=2))
            nightly.save(run / "result.json", dict(steps={"start": dict(state="incomplete", exitCode=2,
                         startedAt="2026-12-18T02:42:00Z", endedAt="2026-12-18T03:08:06Z")}))
            (run / "output/write-engine.log").write_text("Available KV cache memory: -1.48 GiB\n"
                "EngineCore failed to start.\nValueError: No available memory for the cache blocks. secret-text")
            return Mock(returncode=2)

        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=fail)):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
        data = nightly.document(self.folder / "summary.json")
        entry = data["cases"]["TC-02"]
        self.assertEqual(entry["failure"]["code"], "kv-cache-memory")
        self.assertEqual(entry["phase"], "start")
        self.assertEqual(entry["stepDurationsSeconds"], {"start": 1566})
        self.assertIn("-1.48 GiB", entry["error"])
        self.assertNotIn("secret-text", json.dumps(data))
        self.assertIn("downloadSeconds", data["repositories"]["wheel"])

    def acceptance_fixture(self, *, site=None):
        if site is None:
            self.enable(["TC-02"])
        else:
            nightly.save(self.path, site)
        self.plan["repositories"]["wheel"]["version"] = self.wheel["version"]
        hardware = self.hardware
        self.resources.update(**hardware, tpSize=8, weightBytes=1024, engine="vllm_ascend",
                              modelVariant="fp8" if site is None else "w8a8", model="MiniMax-M2.7", connector="ucm")
        self.env.update(INVOCATION_ID="a"*32, TRIGGER_UNIT=acceptance.TIMER,
                        TRIGGER_TIMER_REALTIME_USEC=str(int(time.time()*1_000_000)))
        after = dict(**hardware, containerRemoved=True, status="observed")
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(preflight, "release_state", return_value=after),
              patch.object(nightly.subprocess, "run", side_effect=self.fake)):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 0)
        report = json.loads((self.folder / "summary.json").read_text())
        earlier = self.root / "batch.drill"
        earlier.mkdir()
        failure = dict(report, started=report["started"]-25, finished=report["started"]-15,
                       host=dict(report["host"], invocationId="b"*32), status="incomplete",
                       cases={"TC-02":dict(status="incomplete", phase="configuration")}, exitCode=2)
        for batch, data in ((earlier, failure), (self.folder, report)):
            data.update(batch=batch.name, deliveryFinished=data["finished"]+1,
                        notification=dict(policy="always", state="confirmed"), serviceExitCode=data["exitCode"])
            nightly.save(batch / "notification.json", dict(state="confirmed"))
            nightly.save(batch / "summary.json", data)
            (batch / "run-id").write_text(batch.name)
            (batch / "mode").write_text(data["mode"])
            (batch / "exit-code").write_text(str(data["exitCode"]))
        return report, [self.folder.name, earlier.name]

    def test_download_mode_cannot_change_after_archiving(self):
        report, seen = self.acceptance_fixture()
        nightly.save(self.folder / "summary.json", dict(report, downloadTlsVerified=False))
        with patch.object(acceptance, "journal_matches", return_value=True):
            result = acceptance.check(self.root, self.path, seen)
        self.assertEqual((result["status"], result["reason"]), ("incomplete", "execution-archive-incomplete"))

    def test_insecure_run_keeps_case_proof_but_is_not_formal_acceptance(self):
        report, seen = self.acceptance_fixture()
        report["downloadTlsVerified"] = False
        self.assertTrue(nightly.execution_archive.record(self.folder, report, nightly.save))
        nightly.save(self.folder / "summary.json", report)
        with patch.object(acceptance, "journal_matches", return_value=True):
            result = acceptance.check(self.root, self.path, seen)
        self.assertTrue(result["evidenceVerified"])
        self.assertEqual((result["status"], result["reason"]), ("incomplete", "download-tls-exception"))

    def check_nightly_acceptance(self, mode):
        from importlib.metadata import Distribution
        from test_nightly_wheel import Feed, contract, provider
        feed = Feed()
        day = contract.business_date(time.time())
        feed.add(10, day)
        self.fetcher.side_effect = feed.get
        self.plan = provider.resolve(day, "a2")
        self.wheel = self.plan["candidates"]["wheel"]
        self.expected_mode = mode
        self.env[provider.CHANNEL] = "nightly"
        site = dict(version=2, environment="a2", mode=mode, resources={"exclusive": True},
                    images={"minimax": self.resources["image"]}, models={"MiniMax-M2.7": str(self.root)})
        fake = self.fake

        def simulate_install(cmd, env):
            result = fake(cmd, env)
            run = nightly.progress.identify(Path(env["UCM_SESSION_INDEX"]), mode)
            output = run / "output"
            runtime = output / "runtime"
            runtime.mkdir(exist_ok=True)
            data = json.loads((output / "wheel-result.json").read_bytes())
            with ZipFile(output / "dist" / data["filename"]) as archive:
                archive.extractall(runtime)
            with patch("importlib.metadata.distribution", return_value=Distribution.at(next(runtime.glob("*.dist-info")))):
                contract.install_evidence(output, data, runtime / "ucm/__init__.py")
            return result

        with patch.object(self, "fake", side_effect=simulate_install), \
                patch.object(acceptance, "journal_matches", return_value=True), \
                patch.dict(os.environ, {provider.CHANNEL: "nightly"}, clear=True):
            report, seen = self.acceptance_fixture(site=site)
            self.assertEqual(report["artifactProvider"], "nightly")
            self.assertEqual(report["rc"]["status"], "not-applicable")
            result = acceptance.check(self.root, self.path, seen)
            self.assertEqual(result["status"], "passed", result)
            self.assertEqual(result["version"], self.wheel["version"])
            with patch.dict(os.environ, {provider.CHANNEL: "candidate"}):
                self.assertEqual(acceptance.check(self.root, self.path, seen)["status"], "incomplete")
            entry = report["cases"]["TC-02"]
            (Path(entry["session"]) / result["runId"] / "output/runtime/nightly-install.json").write_bytes(b"{}")
            self.assertEqual(acceptance.check(self.root, self.path, seen)["status"], "incomplete")

    def test_script_nightly_acceptance_checks_the_installed_wheel(self):
        self.check_nightly_acceptance("script")

    def test_dsh_nightly_acceptance_checks_the_installed_wheel(self):
        self.check_nightly_acceptance("dsh")

    def test_tc02_acceptance_requires_timer_receipts_and_next_real_run(self):
        report, seen = self.acceptance_fixture()
        with patch.object(acceptance, "journal_matches", return_value=True):
            self.assertEqual(acceptance.check(self.root, self.path, seen)["status"], "passed")
            for ids in ([], seen[:1], seen[1:]):
                self.assertEqual(acceptance.check(self.root, self.path, ids)["status"], "incomplete")
            for field in ("triggerUnit", "triggerTimeUs"):
                host = dict(report["host"])
                host.pop(field)
                nightly.save(self.folder / "summary.json", dict(report, host=host))
                self.assertFalse(acceptance.check(self.root, self.path, seen)["timerJournal"])
            nightly.save(self.folder / "summary.json", report)
            newer = self.root / "batch.new"
            newer.mkdir()
            nightly.save(newer/"summary.json", dict(mode="check"))
            self.assertEqual(acceptance.check(self.root, self.path, seen)["status"], "passed")
            nightly.save(newer/"summary.json", dict(mode="dsh", batch=newer.name, started=time.time()+5))
            self.assertEqual(acceptance.check(self.root, self.path, seen)["status"], "incomplete")
            self.assertEqual(acceptance.check(self.root, self.path, seen, self.folder.name)["status"], "passed")

    def test_tc02_acceptance_rechecks_artifacts_and_host_evidence(self):
        report, seen = self.acceptance_fixture()
        with patch.object(acceptance.subprocess, "check_output", return_value="BATCH_REPORT=/other"):
            self.assertFalse(acceptance.check(self.root, self.path, seen)["timerJournal"])
        with patch.object(acceptance, "journal_matches", return_value=True):
            for field, value in (("host", dict(report["host"], architecture="x86_64")),
                                 ("mode", "script"), ("configurationSha256", "0"*64),
                                 ("source", "0"*40), ("serviceExitCode", 2)):
                nightly.save(self.folder / "summary.json", dict(report, **{field: value}))
                self.assertEqual(acceptance.check(self.root, self.path, seen)["status"], "incomplete")
            row = report["cases"]["TC-02"]
            row["release"]["containerRemoved"] = False
            nightly.save(self.folder / "summary.json", report)
            self.assertFalse(acceptance.check(self.root, self.path, seen)["resourcesReleased"])
            row["release"]["containerRemoved"] = True
            nightly.save(self.folder / "summary.json", report)
            nightly.save(self.folder / "notification.json", dict(state="unknown"))
            self.assertFalse(acceptance.check(self.root, self.path, seen)["notificationReceipt"])
            (Path(row["session"]) / row["runId"] / "decision-0.json").unlink()
            item = acceptance.check(self.root, self.path, seen)
            self.assertEqual(item["reason"], "evidence-recheck-failed")

    def test_drill_is_fresh_and_cannot_claim_success_for_the_scheduled_run(self):
        self.enable(["TC-02"])
        self.env.update(INVOCATION_ID="c"*32, UCM_NOTIFY_WHEN="always", UCM_DAILY_DRILL="1")
        before = time.time()
        with (patch.object(delivery, "resolve", side_effect=AssertionError("no selection")),
              patch.object(nightly.subprocess, "run", side_effect=AssertionError("no container"))):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
        batch = self.folder
        report = json.loads((batch / "summary.json").read_text())
        report.update(notification=dict(state="confirmed", policy="always"), serviceExitCode=2,
                      deliveryFinished=time.time())
        nightly.save(batch / "summary.json", report)
        nightly.save(batch / "notification.json", dict(state="confirmed"))
        for name, value in (("mode", "dsh"), ("exit-code", "2"), ("run-id", batch.name)):
            (batch / name).write_text(value)
        with patch.object(acceptance, "journal_matches", return_value=True) as journal:
            self.assertEqual(acceptance.check_drill(self.root, self.path, before)["drill"],
                             "expected-failure-confirmed")
            self.assertEqual(journal.call_args.args[2], acceptance.DRILL)
            self.assertEqual(acceptance.check_drill(self.root, self.path, time.time())["drill"], "incomplete")
            self.assertEqual(acceptance.check(self.root, self.path, [batch.name])["status"], "incomplete")
            report["error"] = "Wrong failure"
            nightly.save(batch / "summary.json", report)
            self.assertEqual(acceptance.check_drill(self.root, self.path, before)["drill"], "incomplete")

    def test_report_records_only_confirmed_acceptance_and_preserves_original(self):
        report, received = self.acceptance_fixture()
        path = self.folder / "tc02-acceptance.json"
        original = (self.folder / "summary.json").read_bytes()
        cmd = ["tc02_acceptance.py", "--config", str(self.path), "--archive", str(self.root), "--record"]
        with (patch.object(acceptance, "journal_matches", return_value=True),
              patch.object(sys, "stdout", new_callable=io.StringIO) as stream):
            with patch.object(sys, "argv", cmd):
                self.assertEqual(acceptance.main(), 2)
            self.assertFalse(path.exists())
            with patch.object(sys, "argv", cmd + ["--received", *received]):
                self.assertEqual(acceptance.main(), 0)
            self.assertNotIn("private-key", stream.getvalue())
        self.assertEqual(json.loads(path.read_text())["runId"], report["cases"]["TC-02"]["runId"])
        self.assertEqual((self.folder / "summary.json").read_bytes(), original)

    def test_check_explains_stale_package_without_printing_credentials(self):
        nightly.save(self.folder / "summary.json", dict(
            repositories={"wheel": dict(version="0.1.0rc6")}, source="c"*40, status="incomplete",
            cases={"TC-02": dict(status="incomplete", phase="release-build-required")}))
        with patch.object(sys, "stdout", new_callable=io.StringIO) as stream:
            nightly.describe_check(self.folder, self.env)
        self.assertIn("0.1.0rc6", stream.getvalue())
        self.assertNotIn("private-key", stream.getvalue())

    def test_tc02_daily_uses_only_one_host_wheel_and_never_promotes(self):
        cfg = self.enable(["TC-02"])
        del cfg["mooncake_sha"], cfg["cases"]["TC-03"], cfg["images"]["sglang"]
        nightly.save(self.path, cfg)
        self.env.update(UCM_AUTO_BUILD="1", UCM_RC_PUBLISH="1")
        self.plan["candidates"].pop("mooncake")
        self.plan["repositories"].pop("mooncake")
        with (patch.object(delivery, "resolve", return_value=self.plan) as resolve,
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake) as docker,
              patch.object(promotion, "evaluate") as gate):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 0)
            self.assertEqual(resolve.call_args.args[0], {"wheel"})
            self.assertTrue(resolve.call_args.kwargs["auto"])
            gate.assert_not_called()
            docker.assert_called_once()
            child = docker.call_args.kwargs["env"]
            self.assertEqual(child["UCM_DAILY_MODEL_VARIANT"], "fp8")
            self.assertEqual(child["UCM_TEST_NPU"], "0,1,2,3,4,5,6,7")
            self.assertNotIn("UCM_DAILY_MOONCAKE_BASE", child)
            self.assertFalse(Path(child["UCM_STAGED_CANDIDATE"]).exists())
        report = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["enabledCases"], ["TC-02"])
        self.assertEqual(report["inactiveCases"], ["TC-01", "TC-03", "TC-04", "TC-05"])
        self.assertEqual(list(report["cases"]), ["TC-02"])
        self.assertEqual(report["cases"]["TC-02"]["decisionCount"], 8)
        self.assertEqual(report["cases"]["TC-02"]["frameworkCommit"], "d"*40)
        self.assertEqual(report["repositories"]["wheel"]["download"], "verified")
        self.assertEqual(report["rc"]["status"], "not-applicable")
        self.assertEqual(self.fetcher.call_count, 2)

    def test_two_wheel_cases_share_one_download_but_have_separate_sessions(self):
        self.enable(["TC-05", "TC-02"])
        self.plan["candidates"].pop("mooncake")
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake)):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 0)
        report = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual(list(report["cases"]), ["TC-02", "TC-05"])
        self.assertNotEqual(*[row["runId"] for row in report["cases"].values()])
        self.assertEqual(self.fetcher.call_count, 2)

    def test_new_suite_reuses_one_wheel_and_archives_untampered_decisions(self):
        import shutil
        root = self.root / "testcases"
        shutil.copytree(ROOT / "testcases", root, ignore=shutil.ignore_patterns("TC-06"))
        suite = root / "kvclient"
        extra = suite / "TC-06"
        shutil.copytree(suite / "TC-02", extra)
        case = extra / "case.yaml"
        case.write_text(case.read_text().replace("TC-02", "TC-06") + "scenario: extended\n")
        names = suite / "suite.yaml"
        nightly.save(names, dict(nightly.plans.read(names), enabled_cases=["TC-06", "TC-02"]))
        scenarios = root / "common/scenarios"
        flow = nightly.plans.read(scenarios / "cache_restart_readback.yaml")
        flow["steps"].insert(1, "health")
        nightly.save(scenarios / "extended.yaml", flow)
        nightly.save(self.path, dict(version=2, test_root=str(root), images={"minimax": "sha256:"+"a"*64},
                                     models={"MiniMax-M2.7": str(self.root)}))
        self.plan["candidates"].pop("mooncake")
        with (patch.object(delivery, "resolve", return_value=self.plan) as select,
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake)):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 0)
        report = nightly.plans.read(self.folder / "summary.json")
        self.assertEqual(report["enabledCases"], ["TC-06", "TC-02"])
        self.assertEqual(list(report["cases"]), report["enabledCases"])
        self.assertEqual(report["cases"]["TC-06"]["decisionCount"], 9)
        self.assertEqual(report["cases"]["TC-02"]["decisionCount"], 8)
        self.assertEqual(report["rc"]["status"], "not-applicable")
        self.assertEqual(report["artifacts"], {"TC-02": "wheel", "TC-06": "wheel"})
        self.assertEqual(select.call_args.args[0], {"wheel"})
        self.assertEqual(self.fetcher.call_count, 2)
        self.assertNotIn("private-key", json.dumps(report))
        saved = self.folder / "plans/TC-06/case.json"
        row = report["cases"]["TC-06"]
        self.assertEqual(nightly.plans.digest(nightly.plans.read(saved)), row["planSha256"])
        session = Path(row["session"])
        with self.assertRaises(ValueError):
            nightly.verify_decisions(session / row["runId"])  # default graph lacks the additional health check
        self.assertEqual(promotion.verify_wheel_case(self.folder, "TC-06", row, self.wheel), row["runId"])
        saved.write_text("{}")
        with self.assertRaises((KeyError, ValueError)):
            promotion.verify_wheel_case(self.folder, "TC-06", row, self.wheel)

    def test_ucm_scope_is_independent_but_still_requires_every_wheel_resource_release(self):
        wheel_cases = nightly.plans.rules()["wheel_required"]
        self.enable(wheel_cases)
        self.plan["candidates"].pop("mooncake")
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake)):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 0)
        report = nightly.document(self.folder / "summary.json")
        self.assertEqual(report["missingReleaseCases"], [])
        self.assertEqual(report["inactiveCases"], ["TC-03", "TC-04"])
        self.assertEqual(report["rc"]["status"], "eligible")
        self.assertEqual(sorted(report["rc"]["verified"]), wheel_cases)
        report["phase"] = "rc-gate"
        for name in wheel_cases:
            saved = report["cases"][name].pop("release")
            self.assertEqual(promotion.evaluate(self.folder, report, self.env)["status"], "blocked")
            report["cases"][name]["release"] = saved

    def test_rc_rejects_shared_or_missing_device_observation_even_when_rearchived(self):
        import batch_view
        rc, report = self.simulate()
        self.assertEqual(rc, 0)
        report["phase"] = "rc-gate"
        reviewed = batch_view.review(self.folder, report)
        self.assertEqual(reviewed["status"], "verified")
        self.assertEqual(sorted(reviewed["functionalEvidence"]), sorted(report["enabledCases"]))
        self.assertEqual(reviewed["resourcesReleased"], reviewed["functionalEvidence"])
        for change in (dict(exclusive=False), dict(devicePids={}),
                       dict(devicePids={**self.hardware["devicePids"], "3": [110]})):
            entry = report["cases"]["TC-02"]
            original = entry["release"]
            entry["release"] = dict(original, **change)
            self.assertTrue(nightly.execution_archive.record(self.folder, report, nightly.save))
            with patch.object(promotion, "publish") as publish:
                gate = promotion.evaluate(self.folder, report, dict(self.env, UCM_RC_PUBLISH="1"))
                self.assertEqual(gate["status"], "blocked")
                publish.assert_not_called()
            audit = batch_view.review(self.folder, report)
            self.assertEqual(audit["status"], "incomplete")
            self.assertIn("TC-02", audit["functionalEvidence"])
            self.assertNotIn("TC-02", audit["resourcesReleased"])
            entry["release"] = original

    def test_release_scope_is_independent_of_inactive_drafts(self):
        _, report = self.simulate()
        report.update(phase="rc-gate", inactiveCases=["TC-06"])
        self.assertEqual(promotion.evaluate(self.folder, report, self.env)["status"], "eligible")
        report["enabledCases"].remove("TC-05")
        report["inactiveCases"] = []
        report["configured"].remove("TC-05")
        del report["cases"]["TC-05"]
        with patch.object(promotion, "publish") as publish:
            gate = promotion.evaluate(self.folder, report, dict(self.env, UCM_RC_PUBLISH="1"))
            self.assertEqual(gate["status"], "blocked")
            publish.assert_not_called()

    def test_enabled_cases_fail_closed_before_network(self):
        for names in ([], ["TC-02", "TC-02"], ["TC-09"], [True], "TC-02", None):
            self.enable(names)
            with patch.object(delivery, "resolve") as remote:
                self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
                remote.assert_not_called()
        cfg = self.enable(["TC-02"])
        del cfg["cases"]["TC-02"]
        nightly.save(self.path, cfg)
        for check in (True, False):
            with patch.object(delivery, "resolve") as remote:
                self.assertEqual(nightly.batch(self.path, self.folder, self.env, check), 2)
                remote.assert_not_called()

    def test_broken_host_download_does_not_launch_affected_container(self):
        self.enable(["TC-02", "TC-04"])
        self.wheel_bytes = b"tampered"
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=self.fake) as docker):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
            docker.assert_called_once()
        report = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual(report["cases"]["TC-02"]["phase"], "release-download")
        self.assertEqual(report["cases"]["TC-04"]["status"], "passed")

    def test_tc02_corrupt_stage_is_not_replaced_with_another_download(self):
        self.enable(["TC-02"])
        def corrupt(cmd, env):
            (Path(env["UCM_STAGED_CANDIDATE"]) / "dist" / self.wheel["filename"]).write_bytes(b"wrong")
            return self.fake(cmd, env)
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=corrupt)):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
        self.assertEqual(self.fetcher.call_count, 2)

    def test_tc02_without_readback_evidence_cannot_pass(self):
        self.enable(["TC-02"])
        def missing(cmd, env):
            proc = self.fake(cmd, env)
            file = next(self.root.glob("daily-dsh.*/*/output/readback/test-report.json"))
            file.unlink()
            return proc
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=missing)):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
        report = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual(report["cases"]["TC-02"]["status"], "incomplete")
        self.assertEqual(report["cases"]["TC-02"]["phase"], "report-validation")

    def test_tc02_environment_drift_blocks_even_when_the_rc_gate_is_off(self):
        self.enable(["TC-02"])
        def drift(cmd, env):
            proc = self.fake(cmd, env)
            profile = next(self.root.glob("daily-dsh.*/case.json"))
            nightly.save(profile, dict(json.loads(profile.read_text()), layerwise=False))
            return proc
        with (patch.object(delivery, "resolve", return_value=self.plan),
              patch.object(preflight, "inspect", return_value=self.resources),
              patch.object(nightly.subprocess, "run", side_effect=drift)):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
        report = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual(report["cases"]["TC-02"]["phase"], "report-validation")
        self.assertIn("model profile", report["cases"]["TC-02"]["error"])

    def test_reject_script_and_wrong_candidate(self):
        self.simulate()
        path = self.root / "daily-dsh.00000001"
        with self.assertRaises(ValueError):
            nightly.collect(path, "TC-01", 0, "d" * 64)
        report = json.loads((path / "daily-result.json").read_text())
        report["mode"] = "script"
        nightly.save(path / "daily-result.json", report)
        with self.assertRaises(ValueError):
            nightly.collect(path, "TC-01", 0, self.wheel["lock"])

    def test_manifest_must_include_exactly_the_workflow_steps(self):
        folder = self.root / "run"
        folder.mkdir()
        self.decisions(folder)
        manifest = json.loads((folder / "manifest.json").read_text())
        original = manifest["workflow"]
        for invalid in (original[:-1], original + [original[-1]], original[::-1]):
            with self.subTest(length=len(invalid)):
                nightly.save(folder / "manifest.json", dict(manifest, workflow=invalid))
                with self.assertRaisesRegex(ValueError, "Unexpected (candidate )?workflow"):
                    nightly.verify_decisions(folder)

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
                (session / ("a" * 35 + "4") / "decision-5.log").unlink()
            return process
        with patch.object(delivery, "resolve", return_value=self.plan), patch.object(
                preflight, "inspect", return_value=self.resources), patch.object(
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
                session = self.root / ("daily-dsh.0000000" + name[-1])
                session.mkdir()
                index.write_text(str(session))
                run = "b"*36
                (session / "run-id").write_text(run)
                (session / "exit-code").write_text("1")
                (session / "mode").write_text("dsh")
                nightly.save(session / "daily-result.json", dict(runId=run, mode="dsh", exitCode=1,
                                                                status=state, phase="install"))
                with patch.object(preflight, "inspect", return_value=self.resources), patch.object(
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
            with patch.object(delivery, "resolve") as select:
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

    def test_notification_requires_an_explicit_receipt_and_preserves_case_verdict(self):
        config = dict(self.env, UCM_NOTIFY_WHEN="always", UCM_XIAOLUBAN_TOKEN="secret",
                      UCM_XIAOLUBAN_RECEIVER="fixture", UCM_BUILD_TOKEN_FILE="unused", UCM_RC_TOKEN_FILE="unused")
        path = self.folder / "summary.json"
        for state, code, expected in [("confirmed", 0, 0), ("unknown", 0, 2), ("unknown", 1, 1),
                                      ("unknown", 3, 3), ("confirmed", 2, 2)]:
            status = {0: "passed", 1: "failed", 2: "incomplete", 3: "workflow_error"}[code]
            nightly.save(path, dict(batch=self.folder.name, status=status, caseStatus=status,
                                    exitCode=code, finished=time.time()))
            nightly.save(self.folder / "notification.json", dict(state=state))
            with patch.object(nightly.subprocess, "run", return_value=Mock(returncode=0)) as send:
                self.assertEqual(nightly.finish_delivery(self.folder, code, config), expected)
                send.assert_called_once()
                self.assertEqual(send.call_args.kwargs["env"], {k: v for k, v in config.items()
                                                                 if k.startswith("UCM_XIAOLUBAN_")})
            report = json.loads(path.read_text())
            self.assertEqual((report["caseStatus"], report["exitCode"]), (status, code))
            self.assertEqual(report["serviceExitCode"], expected)
            self.assertEqual(report["notification"]["state"], state)
            self.assertEqual(len(list(audit.pending(self.root))), int(state == "unknown"))
            self.assertNotIn("secret", path.read_text())

    def test_notification_exception_cannot_be_mistaken_for_confirmation(self):
        path = self.folder / "summary.json"
        nightly.save(path, dict(batch=self.folder.name, status="passed", exitCode=0))
        with patch.object(nightly, "notify", side_effect=OSError("secret")):
            self.assertEqual(nightly.finish_delivery(self.folder, 0, self.env), 2)
        self.assertEqual(json.loads(path.read_text())["notification"]["state"], "unknown")
        self.assertNotIn("secret", path.read_text())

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
