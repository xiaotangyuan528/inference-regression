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
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/daily"))
import nightly
import preflight
import images
import releases
import retention
import audit
import download
import delivery
import promotion
from criteria import required_checks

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
        self.resources = dict(image=cfg["images"]["vllm"])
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
                         repositories={kind: dict(status="ready", phase="reuse") for kind in self.choice})

    def fetch(self, url, target=None, options=None, plugin=False):
        if target is None:
            return self.plugin_raw if url.endswith("/mooncake-result.json") else json.dumps(self.manifest).encode()
        payload = self.plugin_bytes if plugin else self.wheel_bytes
        target.write_bytes(payload)
        return hashlib.sha256(payload).hexdigest()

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

    def test_fresh_deployment_requires_fixed_tools_and_fp8_and_preserves_existing_config(self):
        path = self.folder / "nightly.json"
        image = "sha256:" + "8"*64
        cfg = {"model_type": "minimax_m2", "quantization_config": {"quant_method": "fp8"}}
        nightly.save(self.root / "config.json", cfg)
        with self.assertRaisesRegex(ValueError, "weights"):
            preflight.init_tc02(path, image, str(self.root))
        (self.root / "weights.safetensors").write_bytes(b"fixture")
        with self.assertRaisesRegex(ValueError, "complete local"):
            preflight.init_tc02(path, "untrusted:latest", str(self.root))
        self.assertFalse(path.exists())
        info = {"Config": {"Labels": {"kvclient.daily.node": "v24.22.3", "kvclient.daily.dsh": "0.2.2-rc.1"}}}
        with (patch.object(images, "image_metadata", return_value=info),
              patch.object(images, "dependencies") as probe):
            preflight.init_tc02(path, image, str(self.root))
            probe.assert_called_once()
        config = json.loads(path.read_text())
        self.assertEqual(config["enabled_cases"], ["TC-02"])
        self.assertEqual(len(config["cases"]), 5)
        self.assertEqual(config["images"]["minimax"], image)
        self.assertEqual(config["cases"]["TC-02"]["model"], str(self.root))
        with self.assertRaisesRegex(ValueError, "untouched"):
            preflight.init_tc02(path, "sha256:" + "9"*64, str(self.root))
        self.assertEqual(json.loads(path.read_text()), config)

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
        kind = "mooncake" if name in ("TC-03", "TC-04") else "wheel"
        self.assertEqual(env["UCM_RELEASE_LOCK"], self.plan["candidates"][kind]["lock"])
        self.assertNotIn("UCM_BUILD_TOKEN_FILE", env)
        self.assertNotIn("UCM_RC_TOKEN_FILE", env)
        run = "a" * 35 + name[-1]
        session = self.root / ("daily-dsh.0000000" + name[-1])
        (session / run / "output").mkdir(parents=True)
        self.decisions(session / run)
        Path(env["UCM_SESSION_INDEX"]).write_text(str(session))
        (session / "run-id").write_text(run)
        (session / "exit-code").write_text("0")
        (session / "mode").write_text("dsh")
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
            checks = dict.fromkeys(required_checks(name, task), True)
            (output / task).mkdir()
            nightly.save(output / task / "test-report.json", dict(case_id=name, checks=checks,
                         checked=len(checks), passed=len(checks), failed=0, skipped=0))
        case = json.loads((ROOT / "tasks/daily/cases" / (name + ".json")).read_text())
        model = dict(model_type=case["model_type"])
        if env["UCM_DAILY_MODEL_VARIANT"] == "fp8":
            model.update(quantization_config=dict(quant_method="fp8"))
        nightly.save(Path(env["UCM_MODEL"]) / "config.json", model)
        profile = nightly.resolve_case(name, env["UCM_MODEL"], env["UCM_TEST_NPU"],
                                       variant=env["UCM_DAILY_MODEL_VARIANT"])
        profile["model_path"] = "/models/daily"
        nightly.save(session / "case.json", profile)
        nightly.save(session / "daily-result.json", dict(runId=run, mode="dsh", exitCode=0,
                                                         status="passed", phase="passed"))
        return Mock(returncode=0)

    def simulate(self, check=False, effects=None):
        with patch.object(delivery, "resolve", return_value=self.plan), patch.object(
                preflight, "inspect", side_effect=effects, return_value=self.resources), patch.object(
                nightly.subprocess, "run", side_effect=self.fake) as run:
            rc = nightly.batch(self.path, self.folder, self.env, check)
            self.assertEqual(run.call_count, 0 if check else (4 if effects else 5))
        text = (self.folder / "summary.json").read_text()
        self.assertNotIn("private-key", text)
        return rc, json.loads(text)

    def test_preflight_only(self):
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
                self.assertEqual(request.full_url, promotion.API+"123")
                release.update(json.loads(request.data))
            else:
                self.assertEqual(request.full_url, promotion.API+"tags/"+tag)
            return io.BytesIO(json.dumps(release).encode())

        old = {"wheel": "0.1.0rc5", "mooncake": "0.1.0rc1"}
        for kind, version in old.items():
            data = plugin if kind == "mooncake" else self.manifest
            url = releases.release_base(kind, version) + "/" + kind + "-result.json"
            uploaded[url] = json.dumps(dict(data, version=version, source_sha="c"*40,
                                             filename=data["filename"].replace(data["version"], version))).encode()
        with (patch.object(delivery.candidates, "develop", return_value=self.wheel["source_sha"]) as head,
              patch.object(delivery.candidates, "trigger", side_effect=upload) as builds,
              patch.object(releases, "tags", side_effect=lambda k: [releases.REPOS[k][1]+old[k]]),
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
        self.assertEqual(set(data["rc"]["verified"]), set(promotion.REQUIRED))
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
                             list(promotion.REQUIRED))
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
        with (patch.object(delivery, "resolve", side_effect=ValueError("no source")),
              patch.object(nightly.subprocess, "run") as jobs):
            self.assertEqual(nightly.batch(self.path, self.folder, self.env), 2)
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
                            dict(report, configured=list(promotion.REQUIRED)),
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
                session = self.root / ("daily-dsh." + name)
                session.mkdir()
                index.write_text(str(session))
                run = "b"*36
                (session / "run-id").write_text(run)
                (session / "exit-code").write_text("1")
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
