"""Exercise the whole host controller with isolated local candidate feeds and fake container boundaries."""
from contextlib import contextmanager, ExitStack
import hashlib
from importlib import metadata
import io
import json
from pathlib import Path
import shutil
import sys
import tarfile
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts/daily"), str(ROOT / "tasks/daily")]
import test_nightly
from test_nightly_wheel import Feed
import ascend_devices
import assembly
import batch_cases
import batch_inputs
import batch_view
import checkpoints
import execution_archive
import input_policy
import nightly
import nightly_contract
import nightly_wheel
import plans
import plugin
import preflight
import releases
import run_options
import workspace

NAMES = ["TC-02", "TC-01", "TC-03"]


def idle_cards(free):
    return "".join(
        f"| {i} | Ascend950PR | OK | 251 44 0 / 0 |\n"
        f"|   |             | NA | 0 0 / 0 {131072 - value} / 131072 |\n"
        f"| No running processes found in NPU {i} |\n"
        for i, value in enumerate(free))


def plugin_bytes():
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        for name in sorted(plugin.MEMBERS):
            elf = b"\x7fELF\x02\x01" + bytes(10) + b"\x03\x00\xb7\x00" + bytes(80)
            info = tarfile.TarInfo(name)
            info.size = len(elf)
            archive.addfile(info, io.BytesIO(elf))
    return data.getvalue()


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Mixed(unittest.TestCase):
    """Model the ARM64 boundary only. Use real staging, downloads, plans, workflow receipts and audits."""

    def setUp(self):
        host = self.host = test_nightly.Nightly()
        self.addCleanup(host.doCleanups)
        host.setUp()
        self.files = ExitStack()
        self.addCleanup(self.files.close)
        self.layout = workspace.Layout(host.root / "work", host.root / "archive")
        self.env = {**host.env, **self.layout.environment(), "UCM_DAILY_WHEEL_CHANNEL": "nightly",
                    "https_proxy": "https://example.invalid", "GITHUB_TOKEN": "host-only"}
        self.start = time.time()
        self.day = nightly_contract.business_date(self.start)
        self.feed = Feed(self)
        self.feed.add(2, self.day)
        self.sdk = "a" * 40
        self.site = dict(version=2, environment="a2", enabled_cases=NAMES.copy(), mode="script",
                         resources={"exclusive": True}, artifacts={"wheel": {"source": "nightly"},
                         "mooncake": {"source": "release", "master": "managed"}}, models={}, images={})
        cfg = plans.site_config(self.site)
        for name, row in cfg["cases"].items():
            self.site["images"][row["image"]] = host.resources["image"]
            folder = host.root / name
            folder.mkdir()
            checkpoints.bind(self.site, row["profile"], str(folder))
        host.plugin_bytes = plugin_bytes()
        host.plugin.update(sha256=digest(host.plugin_bytes), mooncake_sha=cfg["mooncake_sha"], source_sha=self.sdk,
                           version="0.1.0rc4", filename="kvclient-mooncake-0.1.0rc4-linux-aarch64.tar.gz")
        host.plugin_raw = json.dumps(host.plugin).encode()
        self.pin = dict(source_sha=self.sdk, store_sha=cfg["mooncake_sha"], version=host.plugin["version"],
                        manifest_sha256=digest(host.plugin_raw))
        self.files.enter_context(patch.object(input_policy, "pinned_plugin", return_value=self.pin))
        self.files.enter_context(patch.object(releases, "fetch", side_effect=host.fetch))
        self.inspect_site = preflight.inspect
        self.files.enter_context(patch.object(preflight, "inspect", side_effect=self.inspect))
        self.files.enter_context(patch.object(batch_cases.mooncake_master, "master", side_effect=self.master))
        self.files.enter_context(patch.object(nightly.subprocess, "run", side_effect=self.docker))
        self.downloads = []
        self.attempts = []
        self.failures = {}
        self.calls = []
        self.masters = []
        host.fetcher.side_effect = self.fetch
        self.wheel = nightly_wheel.resolve(self.day, "a2", get=self.feed.get)["candidates"]["wheel"]
        host.plan["candidates"] = dict(wheel=self.wheel, mooncake=dict(lock=digest(host.plugin_raw)))
        self.feed.calls.clear()

    def a5_site(self, *, wheel=None, free=(123000,) * 6, names=None):
        from test_trial_budget import host as npu_info
        self.site = plans.read(ROOT / "config/trials/a5-assembly.json")
        if names:
            self.site["enabled_cases"] = list(names)
        cfg = plans.site_config(self.site)
        for name, row in cfg["cases"].items():
            if name in self.site["enabled_cases"]:
                self.site["images"].setdefault(row["image"], "sha256:" + digest(name.encode()))
                folder = self.host.root / Path(row["model"]).name
                folder.mkdir(exist_ok=True)
                checkpoints.bind(self.site, row["profile"], str(folder))
                self.host.write_model(row["profile"], folder, row.get("variant", "default"))
                (folder / "tokenizer.json").write_text("{}")
                (folder / "model.safetensors").write_bytes(test_nightly.w8a8_fixture.shard())
        self.host.hardware.update(cardModels={str(i): "Ascend950PR" for i in range(8)},
                                  freeHBMmb={str(i): 123000 for i in range(8)},
                                  totalHBMmb={str(i): 131072 for i in range(8)}, exclusive=False)
        self.host.resources.update(self.host.hardware)
        self.host.release.return_value.update(self.host.hardware)
        self.files.enter_context(patch("trial_budget.subprocess.check_output",
                                       side_effect=[npu_info([value] * 8) for value in free]))
        self.feed = Feed(self)
        self.feed.add(2, self.day, a5=True, bundle=wheel)
        self.wheel = nightly_wheel.resolve(self.day, "a5", get=self.feed.get)["candidates"]["wheel"]
        self.host.plan["candidates"]["wheel"] = self.wheel
        self.feed.calls.clear()

    def fetch(self, url, **kwargs):
        if kwargs.get("target") is not None:
            self.downloads.append(url)
        if "mooncake" in url:
            return self.host.fetch(url, target=kwargs.get("target"), plugin=True)
        return self.feed.get(url, **kwargs)

    def inspect(self, row, name, env, folder, catalog):
        self.attempts.append(name)
        if name in self.failures:
            raise self.failures[name]
        if self.site["environment"] == "a5" or "profile_set" in self.site:
            sample = self.host.hardware.copy()
            for field in ("cardModels", "freeHBMmb", "totalHBMmb", "devicePids"):
                sample[field] = {i: sample[field][i] for i in row["devices"].split(",")}
            with (patch.object(preflight, "hardware", return_value=sample),
                  patch.object(catalog, "prepare"), patch.object(preflight.images, "probe_master")):
                return self.inspect_site(row, name, env, folder, catalog)
        return dict(self.host.resources, image=row["image"])

    @contextmanager
    def master(self, image, path, receipt, *, avoid_port=None):
        self.assertTrue(path.is_file())
        self.assertFalse(self.masters)
        self.masters.append(path)
        receipt.update(policy="managed", owner="a" * 32, container="b" * 64, ready=True, port=41000, adminPort=41001)
        try:
            yield
            receipt.update(keptAlive=True)
        finally:
            receipt.update(removed=True)
            self.masters.pop()

    def docker(self, cmd, env):
        name = env["UCM_DAILY_CASE"]
        self.calls.append(name)
        self.assertNotIn("https_proxy", env)
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertNotIn("UCM_DAILY_GITHUB_TOKEN_FILE", env)
        self.assertNotIn("UCM_DAILY_NIGHTLY_DISPATCH", env)
        is_plugin = plans.read(Path(env["UCM_CASE_PLAN"]))["connector"] == "mooncake"
        self.assertEqual(env["UCM_DAILY_SDK_SHA"], self.sdk if is_plugin else self.wheel["source_sha"])
        self.assertEqual(bool(self.masters), is_plugin)
        self.assertEqual("UCM_DAILY_MC_SHA" in env, is_plugin)
        self.assertEqual("UCM_DAILY_MOONCAKE_BASE" in env, is_plugin)
        self.assertEqual("UCM_DAILY_WHEEL_BASE" in env, not is_plugin)
        self.assertEqual("UCM_MOONCAKE_CONFIG" in env, is_plugin)
        result = self.host.fake(cmd, env)
        if not is_plugin:
            output = nightly.progress.identify(Path(env["UCM_SESSION_INDEX"]), self.host.expected_mode) / "output"
            runtime = output / "runtime"
            runtime.mkdir()
            data = json.loads((output / "wheel-result.json").read_bytes())
            with ZipFile(output / "dist" / data["filename"]) as archive:
                archive.extractall(runtime)
            installed = metadata.Distribution.at(next(runtime.glob("*.dist-info")))
            with patch("importlib.metadata.distribution", return_value=installed):
                nightly_contract.install_evidence(output, data, runtime / "ucm/__init__.py")
        return result

    def launch(self, expected=0, *, check=False, options=None, clock=None):
        host = self.host
        host.expected_mode = self.site["mode"]
        nightly.save(host.path, self.site)
        kind = workspace.trigger(check, options or run_options.Selection(), nightly.service_context(self.env))
        self.folder = self.layout.create(kind, clock.epoch if clock else self.start)
        code = nightly.batch(host.path, self.folder, self.env, check, options=options, clock=clock or
                             workspace.Clock(self.start, self.start, "host"))
        if not check:
            nightly.finish_delivery(self.folder, code, self.env)
        report = nightly.document(self.folder / "summary.json")
        self.assertEqual(code, expected, (report.get("error"), {k: (v["phase"], v.get("error"))
                                               for k, v in report["cases"].items()}))
        self.assertNotIn("host-only", str(report))
        self.assertEqual(set(report["cases"]), set(report["enabledCases"]))
        self.assertFalse(self.masters)
        if not check:
            self.assertEqual(execution_archive.verify(self.folder, report), "verified")
        return report

    def test_real_boundaries_reuse_with_separate_installations(self):
        for mode in ("script", "dsh"):
            self.site["mode"] = mode
            self.calls.clear()
            with self.subTest(mode=mode):
                report = self.launch()
                self.assertEqual(self.calls, NAMES)
                self.assertEqual(report["executionOrder"], self.calls)
                self.assertEqual(report["artifactProvider"], "mixed")
                self.assertNotIn("source", report)
                self.assertEqual(report["sources"], dict(wheel=self.wheel["source_sha"], mooncake=self.sdk))
                self.assertEqual(report["rc"]["status"], "not-applicable")
                self.assertEqual(len({row["runId"] for row in report["cases"].values()}), 3)
                self.assertEqual({r["cache"] for r in report["repositories"].values()},
                                 {"miss" if mode == "script" else "hit"})
                self.assertEqual(len([u for u in self.downloads if u.endswith(".whl")]), 1)
                self.assertEqual(len([u for u in self.downloads if u.endswith(".tar.gz")]), 1)
                review = batch_view.review(self.folder, report)
                self.assertEqual(review["status"], "verified", review)
                self.assertEqual(review["resourcesReleased"], NAMES)
                for name in NAMES:
                    self.assertTrue((self.folder / name / "report.json").is_file())
                    self.assertEqual(Path(report["cases"][name]["session"]).parent, self.folder / name / "work")

    def a2_trial(self):
        from test_a2_modelslim import checkpoint
        self.site = plans.read(ROOT / "config/trials/a2-modelslim.json")
        cfg = plans.site_config(self.site)
        for name in cfg["enabled_cases"]:
            row = cfg["cases"][name]
            folder = self.host.root / name
            self.site["images"][row["image"]] = "sha256:" + digest(name.encode())
            checkpoints.bind(self.site, row["profile"], str(folder))
            if checkpoints.indexed(row["profile"]):
                checkpoint(folder, row["profile"])
            else:
                self.host.write_model(row["profile"], folder, row["variant"])
                (folder / "tokenizer.json").write_text("{}")
                (folder / "model.safetensors").write_bytes(test_nightly.w8a8_fixture.shard())
        self.files.enter_context(patch.object(self.host, "write_model", return_value=None))
        self.host.hardware.update(exclusive=False, hostAvailableBytes=256 * 2**30)
        self.host.release.side_effect = lambda run, row, before: {
            **before, "status": "observed", "containerRemoved": True}
        return run_options.Selection(cases=tuple(cfg["enabled_cases"]), shared=True)

    def test_a2_modelslim_cannot_be_scheduled_or_deliver_notifications(self):
        self.a2_trial()
        nightly.save(self.host.path, self.site)
        self.env.update(INVOCATION_ID="f"*32, TRIGGER_UNIT="kvclient-daily.timer",
                        TRIGGER_TIMER_REALTIME_USEC=str(int(self.start * 1e6)))
        self.env.update(UCM_NOTIFY_WHEN="always", UCM_DAILY_NIGHTLY_DISPATCH="1", UCM_RC_PUBLISH="1")
        folder = self.layout.create("trial", self.start)
        code = nightly.batch(self.host.path, folder, self.env)
        self.assertEqual(code, 2)
        self.assertEqual(nightly.finish_delivery(folder, code, self.env), 2)
        report = nightly.document(folder / "summary.json")
        self.assertTrue(report["trial"] and report["trialOnly"])
        self.assertIn("试跑配置不能用作正式定时任务", report["error"])
        self.assertEqual(report["notification"], {"policy": "off", "state": "disabled"})
        self.assertEqual(report["cases"], {})
        self.assertFalse(self.calls)

    def test_a2_modelslim_replays_mixed_trial_and_rejects_changed_mount_evidence(self):
        options = self.a2_trial()
        for mode in ("script", "dsh"):
            self.site["mode"] = mode
            self.calls.clear()
            report = self.launch(options=options)
            review = batch_view.review(self.folder, report)
            self.assertEqual((review["status"], review["caseStatus"], review["trial"]), ("verified", "passed", True))
            self.assertEqual(self.calls, list(options.cases))
            self.assertEqual(review["functionalEvidence"], self.calls)
            self.assertEqual(review["resourcesReleased"], self.calls)
            first = Path(report["cases"]["TC-01"]["session"]) / "case.json"
            runtime = assembly.expand_case(plans.site_config(self.site), "TC-01")
            resources = report["cases"]["TC-01"]["resources"]
            nightly.verify_runtime(first.parent, "TC-01", runtime, resources)
            original = plans.read(first)
            modified = plans.read(first)
            modified["engine_options"]["engram_config"]["cpu_offload"] = 1
            for altered in (modified, dict(original, expert_parallel=1), dict(original, model_type="other")):
                nightly.save(first, altered)
                with self.assertRaisesRegex(ValueError, "Running model profile"):
                    nightly.verify_runtime(first.parent, "TC-01", runtime, resources)
                invalid = batch_view.review(self.folder, report)
                self.assertNotIn("TC-01", invalid["functionalEvidence"])
                self.assertNotEqual(invalid["status"], "verified")
            nightly.save(first, original)
            session = Path(report["cases"]["TC-04"]["session"])
            mounted = plans.read(session / "case.json")
            nightly.save(session / "case.json", dict(mounted, weight_index_sha256="f" * 64))
            self.assertNotIn("TC-04", batch_view.review(self.folder, report)["functionalEvidence"])
            nightly.save(session / "case.json", mounted)
            self.assertEqual(batch_view.review(self.folder, report)["status"], "verified")

    def test_a2_invalid_offload_files_do_not_block_the_second_engine_or_other_source(self):
        options = self.a2_trial()
        (self.host.root / "TC-01/engram.safetensors").unlink()
        report = self.launch(2, options=options)
        self.assertEqual(report["cases"]["TC-01"]["phase"], "preflight")
        self.assertEqual(self.calls, ["TC-02", "TC-03", "TC-04"])
        review = batch_view.review(self.folder, report)
        self.assertEqual(review["caseStatus"], "incomplete")
        self.assertEqual(review["functionalEvidence"], self.calls)

    def test_a5_all_profiles_share_two_inputs_and_keep_five_independent_receipts(self):
        names = [*NAMES, "TC-04", "TC-05"]
        self.env["UCM_SHARED_HBM_RESERVE_GIB"] = "8"
        self.a5_site(names=names, free=[121000] * 20)
        for mode in ("script", "dsh"):
            self.site["mode"] = mode
            self.calls.clear()
            with self.subTest(mode=mode):
                report = self.launch()
                self.assertEqual(report["executionOrder"], names)
                self.assertEqual(self.calls, names)
                self.assertEqual(len({row["runId"] for row in report["cases"].values()}), 5)
                self.assertEqual(set(report["repositories"]), {"wheel", "mooncake"})
                self.assertEqual(len([u for u in self.downloads if u.endswith(".whl")]), 1)
                self.assertEqual(len([u for u in self.downloads if u.endswith(".tar.gz")]), 1)
                self.assertEqual(report["budget"]["configuredSeconds"], 66000)
                self.assertEqual(report["budget"]["remainingSeconds"], 6000)
                review = batch_view.review(self.folder, report)
                self.assertEqual((review["status"], review["caseStatus"]), ("verified", "passed"), review)
                self.assertEqual(review["functionalEvidence"], names)
                self.assertEqual(review["resourcesReleased"], names)
                self.assertEqual(review["rc"], "not-applicable")

    def test_same_id_replacement_then_removal_keeps_historical_proof_and_release_scope(self):
        root = self.host.root / "testcases"
        shutil.copytree(plans.CASES, root)
        self.site.update(test_root=str(root), enabled_cases=["TC-02", "TC-03"], execution_order="assigned")
        required = plans.rules()["wheel_required"]
        original = self.launch()
        folder = self.folder
        suite = root / "kvclient"
        case = suite / "TC-02/case.yaml"
        nightly.save(case, dict(plans.read(case), max_answer_tokens=512))
        replacement = self.launch()
        self.assertNotEqual(original["cases"]["TC-02"]["planSha256"],
                            replacement["cases"]["TC-02"]["planSha256"])
        self.assertEqual(original["cases"]["TC-03"]["planSha256"],
                         replacement["cases"]["TC-03"]["planSha256"])
        self.assertEqual(replacement["repositories"]["wheel"]["cache"], "hit")
        new = suite / "TC-90"
        new.mkdir()
        nightly.save(new / "case.yaml", dict(plans.read(case), id="TC-90"))
        self.site["enabled_cases"] = ["TC-03", "TC-90"]
        manifest = suite / "suite.yaml"
        nightly.save(manifest, dict(plans.read(manifest), enabled_cases=["TC-90"]))
        case.unlink()
        changed = self.launch()
        self.assertEqual(changed["executionOrder"], ["TC-03", "TC-90"])
        self.assertEqual(changed["artifacts"], {"TC-03": "mooncake", "TC-90": "wheel"})
        self.assertEqual(plans.rules()["wheel_required"], required)
        self.assertIn("TC-02", required)
        self.assertEqual(batch_view.review(folder, original)["status"], "verified")
        self.assertEqual(batch_view.review(self.folder, changed)["status"], "verified")

    def test_dynamic_tp_uses_host_evidence_at_collection_and_replay_without_mutating_plan(self):
        self.site.update(enabled_cases=["TC-05"])
        report = self.launch()
        row = report["cases"]["TC-05"]
        frozen = plans.verify_snapshot(self.folder, "TC-05", row["planSha256"])
        self.assertNotIn("tensor_parallel_size", frozen)
        session = Path(row["session"])
        io_path = session / row["runId"] / "output/readback/io.json"
        original = plans.read(io_path)

        def collect():
            nightly.collect(session, "TC-05", 0, self.wheel["lock"], frozen, mode="script",
                            resources=row["resources"])

        collect()
        self.assertEqual(batch_view.review(self.folder, report)["status"], "verified")
        for count in (1, 2, 15):
            nightly.save(io_path, dict(original, callbacks=original["callbacks"][:count]))
            with self.assertRaisesRegex(ValueError, "callbacks"):
                collect()
            self.assertEqual(batch_view.review(self.folder, report)["functionalEvidence"], [])
        nightly.save(io_path, original)
        for tp in (1, False, 8.0, None):
            row["resources"]["tpSize"] = tp
            with self.assertRaisesRegex(ValueError, "TP"):
                collect()
            self.assertEqual(batch_view.review(self.folder, report)["functionalEvidence"], [])
        row["resources"]["tpSize"] = 8
        runtime_file = session / "case.json"
        runtime = plans.read(runtime_file)
        for changes in ({"visible_devices": ["0"]}, {"visible_devices": list("12345678")},
                        {"npu_count": 8.0}, {"tensor_parallel_size": 8.0}, {"data_parallel_size": True}):
            with self.subTest(changes=changes):
                nightly.save(runtime_file, dict(runtime, **changes))
                with self.assertRaisesRegex(ValueError, "TP"):
                    collect()
                self.assertEqual(batch_view.review(self.folder, report)["functionalEvidence"], [])
        nightly.save(runtime_file, runtime)
        self.assertEqual(plans.digest(frozen), row["planSha256"])
        self.assertEqual(batch_view.review(self.folder, report)["status"], "verified")

    def test_failed_master_preflight_and_low_memory_do_not_cancel_other_consumers(self):
        names = [*NAMES, "TC-04", "TC-05"]
        self.env["UCM_SHARED_HBM_RESERVE_GIB"] = "8"
        self.a5_site(names=names, free=[121000] * 4 + [55000] + [121000] * 5)
        self.failures["TC-02"] = ValueError("unavailable model")
        attempts = []

        def isolated(image, path, receipt, **kwargs):
            attempts.append(path)
            if len(attempts) == 1:
                raise OSError("master not ready")
            return self.master(image, path, receipt, **kwargs)

        with patch.object(batch_cases.mooncake_master, "master", side_effect=isolated):
            report = self.launch(2)
        self.assertEqual([p.parent.parent.name for p in attempts], ["TC-03", "TC-04"])
        self.assertEqual(self.calls, ["TC-01", "TC-04"])
        self.assertEqual({k: v["phase"] for k, v in report["cases"].items()}, {
            "TC-02": "preflight", "TC-01": "passed", "TC-03": "master-start",
            "TC-04": "passed", "TC-05": "configuration"})
        self.assertIn("55000 MiB", report["cases"]["TC-05"]["error"])
        self.assertTrue(report["cases"]["TC-04"]["master"]["removed"])
        self.assertEqual(report["status"], "incomplete")
        review = batch_view.review(self.folder, report)
        self.assertEqual((review["status"], review["caseStatus"]), ("verified", "incomplete"), review)
        self.assertEqual(review["functionalEvidence"], self.calls)

    def test_check_never_downloads_or_starts_master_or_inference(self):
        result = self.launch(check=True)
        self.assertFalse(self.calls)
        self.assertFalse(self.downloads)
        self.assertFalse(result["executionOrder"])
        self.assertEqual(result["status"], "ready")
        self.assertFalse(batch_cases.mooncake_master.master.called)
        self.assertNotIn("serviceExitCode", result)

    def test_plugin_only_does_not_query_nightly_or_inherit_wheel(self):
        self.site["enabled_cases"] = ["TC-03"]
        with patch.object(nightly_wheel, "select", side_effect=AssertionError("unneeded Wheel")):
            report = self.launch()
        self.assertEqual(report["artifactProvider"], "release")
        self.assertEqual(report["source"], self.sdk)
        self.assertEqual(set(report["repositories"]), {"mooncake"})
        self.assertTrue(report["cases"]["TC-03"]["master"]["removed"])

    def test_inactive_malformed_provider_does_not_block_wheel(self):
        self.site["enabled_cases"] = ["TC-01"]
        self.site["artifacts"]["mooncake"] = {"source": "untrusted"}
        with patch.object(releases, "read", side_effect=AssertionError("unneeded plugin")):
            report = self.launch()
        self.assertEqual(report["artifactProvider"], "nightly")
        self.assertEqual(report["source"], self.wheel["source_sha"])

    def test_image_probe_and_case_assembly_fail_independently(self):
        self.site["enabled_cases"] = ["TC-77", *NAMES]
        self.failures["TC-02"] = AttributeError("do not record host-only")
        result = self.launch(2)
        self.assertEqual(self.calls, NAMES[1:])
        self.assertEqual(result["cases"]["TC-77"]["phase"], "configuration")
        self.assertEqual(result["cases"]["TC-02"]["phase"], "preflight")
        self.assertEqual(result["cases"]["TC-02"]["error"], "AttributeError")
        self.assertNotIn("host-only", (self.folder / "summary.json").read_text())
        self.assertEqual(batch_view.review(self.folder, result)["functionalEvidence"], NAMES[1:])

    def test_each_step_failure_and_shutdown_failure_keep_initial_cause(self):
        original = nightly.execute

        def execute(name, row, cmd, env, folder, entry, check, catalog):
            actual = original(name, row, cmd, env, folder, entry, check, catalog)
            if name == "TC-02":
                entry.update(phase=phase, status=status, error="first issue")
                return code
            return actual

        def release(run, row, before):
            if run.endswith("2"):
                return {"status": "unknown"}
            return {"status": "observed", "containerRemoved": True, **self.host.hardware}

        for phase, code, status in (("install", 2, "incomplete"), ("start", 2, "incomplete"),
                                    ("write", 1, "failed"), ("restart", 2, "incomplete"),
                                    ("readback", 1, "failed"), ("orchestration", 3, "workflow_error"),
                                    ("report-validation", 2, "incomplete")):
            with self.subTest(phase=phase), patch.object(nightly, "execute", side_effect=execute), \
                    patch.object(preflight, "release_state", side_effect=release), \
                    patch.object(ascend_devices, "container_present", return_value=False):
                self.calls.clear()
                result = self.launch(code)
                first = result["cases"]["TC-02"]
                self.assertEqual((first["phase"], first["error"]), (phase, "first issue"))
                self.assertEqual(first["secondaryErrors"][0]["phase"], "resource-release")
                self.assertEqual(self.calls, NAMES)
                self.assertEqual(result["cases"]["TC-01"]["status"], "passed")
                self.assertGreaterEqual(self.attempts.count("TC-01"), 2)

    def test_wheel_errors_release_the_independent_group(self):
        for failure in (ValueError("quota"), TimeoutError("deadline"), RuntimeError("malformed metadata"),
                        AttributeError("host-only"), nightly_wheel.MissingNightly("no publication")):
            with self.subTest(failure=type(failure)), patch.object(nightly_wheel, "select", side_effect=failure):
                self.calls.clear()
                result = self.launch(2)
                self.assertEqual(self.calls, ["TC-03"])
                for name in NAMES[:2]:
                    self.assertEqual(result["cases"][name]["phase"], "release-selection")
                self.assertEqual(result["cases"]["TC-03"]["status"], "passed")
                self.assertNotIn("wheel", result["candidates"])

    def test_failed_newer_build_preserves_assigned_mooncake_cases_and_failure_receipt(self):
        names = ["TC-01", "TC-02", "TC-03", "TC-04"]
        self.env.update(UCM_SHARED_HBM_RESERVE_GIB="8", INVOCATION_ID="f"*32, TRIGGER_UNIT="kvclient-daily.timer",
                        TRIGGER_TIMER_REALTIME_USEC=str(int(self.start * 1e6)))
        self.a5_site(names=names, free=[121000] * 15)
        self.site["execution_order"] = "assigned"
        state = self.feed.inventory(None, chip="A5", day=self.day)
        state.update(status="failed", latest_build=dict(run_id=3103, sequence=3, status="failed", phase="publish",
                     chip="A5", business_date=self.day, url="https://example.invalid/run/3103"))
        self.feed.status.side_effect = None
        self.feed.status.return_value = state
        with patch.object(nightly_wheel.nightly_dispatch, "request") as request:
            report = self.launch(2)
        request.assert_not_called()
        self.assertEqual(self.calls, names[2:])
        self.assertNotIn("wheel", report["candidates"])
        self.assertEqual(report["repositories"]["wheel"]["nightly"], state)
        for name in names[:2]:
            self.assertEqual(report["cases"][name]["phase"], "release-selection")
            self.assertIn("3103", report["cases"][name]["error"])
        review = batch_view.review(self.folder, report)
        self.assertEqual((review["status"], review["caseStatus"], review["serviceExitCode"]),
                         ("verified", "incomplete", 2))
        self.assertEqual(review["functionalEvidence"], names[2:])

    def test_third_case_runs_while_the_wheel_source_is_waiting(self):
        from threading import Event
        done = Event()
        self.env.update(INVOCATION_ID="f"*32, TRIGGER_UNIT="kvclient-daily.timer",
                        TRIGGER_TIMER_REALTIME_USEC=str(int(self.start * 1e6)))
        original = nightly.execute

        def waiting(*args, **kwargs):
            self.assertGreater(kwargs["deadline"], time.monotonic())
            kwargs["on_wait"]()
            self.assertTrue(done.wait(4), "a ready independent case must run before the wait ends")
            return dict(source=self.wheel["source_sha"], candidates={"wheel": self.wheel},
                        repositories={"wheel": dict(status="ready", phase="nightly", version=self.wheel["version"])})

        def execute(*args, **kwargs):
            status = original(*args, **kwargs)
            if args[0] == "TC-03":
                done.set()
            return status

        with patch.object(nightly_wheel, "select", side_effect=waiting) as resolve, \
                patch.object(nightly, "execute", side_effect=execute):
            result = self.launch()
        self.assertEqual(resolve.call_count, 1)
        self.assertEqual(self.calls, ["TC-03", "TC-02", "TC-01"])
        self.assertEqual(result["executionOrder"], self.calls)
        self.assertEqual(result["enabledCases"], NAMES)
        self.assertTrue(result["cases"]["TC-03"]["master"]["keptAlive"])

    def test_formal_site_waits_for_its_first_source_without_reordering(self):
        from threading import Event
        plugin_ready = Event()
        template = plans.read(ROOT / "config/sites/a5-daily.json")
        names = template["enabled_cases"]
        self.assertEqual(names, ["TC-01", "TC-02", "TC-03", "TC-04"])
        self.a5_site(names=names, free=[123000] * 10)
        self.site["images"] = template["images"]
        self.site["execution_order"] = template["execution_order"]
        self.env.update(INVOCATION_ID="f"*32, TRIGGER_UNIT="kvclient-daily.timer",
                        TRIGGER_TIMER_REALTIME_USEC=str(int(self.start * 1e6)))
        prepare = batch_inputs.Preparation.prepare

        def release_first(worker, policies, polling):
            if "wheel" in policies:
                polling["on_wait"]()
                self.assertTrue(plugin_ready.wait(5))
            result = prepare(worker, policies, polling)
            if "mooncake" in policies:
                plugin_ready.set()
            return result

        with patch.object(batch_inputs.Preparation, "prepare", release_first):
            report = self.launch()
        self.assertEqual(self.calls, names)
        review = batch_view.review(self.folder, report)
        self.assertEqual((review["status"], review["executionOrder"], review["executionPolicy"]),
                         ("verified", names, "assigned"))
        self.assertEqual(review["functionalEvidence"], names)
        self.assertEqual(review["resourcesReleased"], names)
        self.assertEqual(report["budget"]["configuredSeconds"], 56400)
        self.assertEqual([report["cases"][name]["master"]["removed"] for name in names[2:]], [True, True])
        self.assertEqual(sum(u.endswith(".tar.gz") for u in self.downloads), 1)
        self.assertEqual(sum(u.endswith(".whl") for u in self.downloads), 1)
        self.assertEqual(report["triggerKind"], "daily")
        self.assertFalse(report["trial"])

    def test_assigned_wheel_timeout_still_releases_the_independent_plugin(self):
        self.site.update(enabled_cases=["TC-01", "TC-02", "TC-03"], execution_order="assigned")
        self.env.update(INVOCATION_ID="f"*32, TRIGGER_UNIT="kvclient-daily.timer",
                        TRIGGER_TIMER_REALTIME_USEC=str(int(self.start * 1e6)))

        def expired(*args, **kwargs):
            kwargs["on_wait"]()
            raise TimeoutError("no wheel")

        with patch.object(nightly_wheel, "select", side_effect=expired):
            report = self.launch(2)
        self.assertEqual(self.calls, ["TC-03"])
        self.assertEqual(report["executionOrder"], self.calls)
        self.assertEqual(report["cases"]["TC-03"]["status"], "passed")
        for name in ("TC-01", "TC-02"):
            self.assertEqual(report["cases"][name]["status"], "incomplete")

    def test_plugin_assembly_download_and_service_failures(self):
        self.site["enabled_cases"] = ["TC-03", "TC-02", "TC-01"]
        for phase, effect in (
                ("configuration", patch.object(input_policy, "pinned_plugin", side_effect=ValueError("Store"))),
                ("release-selection", patch.object(releases, "read", side_effect=ValueError("plugin"))),
                ("release-download", patch.object(plugin, "inspect_bundle", side_effect=ValueError("bad ELF"))),
                ("master-start", patch.object(batch_cases.mooncake_master, "master", side_effect=OSError("master")))):
            with self.subTest(phase=phase), effect:
                self.calls.clear()
                report = self.launch(2)
                self.assertEqual(report["cases"]["TC-03"]["phase"], phase)
                self.assertEqual(self.calls, NAMES[:2])
                self.assertEqual(report["cases"]["TC-01"]["status"], "passed")

    def test_cache_rechecks_and_repairs_only_the_invalid_binding(self):
        first = self.launch()
        wheel_cache = self.layout.work / "cache/wheels" / first["repositories"]["wheel"]["cacheKey"]
        data = wheel_cache / "dist" / self.wheel["filename"]
        data.write_bytes(b"corrupt archive")
        second = self.launch()
        self.assertEqual(second["repositories"]["wheel"]["cache"], "replaced")
        self.assertEqual(second["repositories"]["mooncake"]["cache"], "hit")
        self.assertEqual(len([u for u in self.downloads if u.endswith(".whl")]), 2)
        self.assertEqual(len([u for u in self.downloads if u.endswith(".tar.gz")]), 1)
        self.assertEqual(digest(data.read_bytes()), self.wheel["sha256"])
        self.assertEqual(len(list(wheel_cache.parent.glob(".invalid-*"))), 1)
        self.assertFalse(list(wheel_cache.parent.glob(".stage-*")))

    def test_report_write_failure_is_local_and_never_counts_as_success(self):
        real_save = nightly.save

        def save(path, data):
            if path.parts[-2:] == ("TC-02", "report.json"):
                raise OSError("out of space")
            real_save(path, data)

        with patch.object(nightly, "save", side_effect=save):
            report = self.launch(2)
        self.assertEqual(self.calls, NAMES)
        self.assertEqual(report["cases"]["TC-02"]["phase"], "case-archive")
        self.assertEqual(set(report["caseReports"]), set(NAMES[1:]))
        self.assertEqual(batch_view.review(self.folder, report)["resourcesReleased"], NAMES[1:])

    def test_a5_remeasure_shared_budget_before_each_launch_and_replay(self):
        self.env["UCM_SHARED_HBM_RESERVE_GIB"] = "8"
        self.a5_site(free=(91000, 115000, 92000, 121000, 100000, 111000))
        report = self.launch()
        self.assertEqual(self.calls, NAMES)
        self.assertEqual([report["sharedHbm"][n]["freeMiB"]["0"] for n in NAMES], [121000, 100000, 111000])
        self.assertEqual(report["sharedHbm"]["TC-02"]["utilization"], 0.85)
        self.assertLess(report["sharedHbm"]["TC-01"]["utilization"], 0.9)
        self.assertEqual(report["cases"]["TC-01"]["resources"]["dpSize"], 8)
        self.assertEqual(report["cases"]["TC-02"]["resources"]["tpSize"], 8)
        self.assertEqual(batch_view.review(self.folder, report)["status"], "verified")
        self.assertEqual(report["cases"]["TC-03"]["resources"]["checkpointQuantization"], "w8a8_mxfp8")

    def test_failure_after_waiting_for_artifact_does_not_spend_the_next_cases_budget(self):
        self.env["UCM_SHARED_HBM_RESERVE_GIB"] = "8"
        self.a5_site(free=(123000, 123000, 123000, 41000, 119000, 119000))
        report = self.launch(2)
        self.assertEqual(self.calls, NAMES[1:])
        self.assertNotEqual(report["cases"]["TC-02"]["status"], "passed")
        self.assertEqual(batch_view.review(self.folder, report)["functionalEvidence"], NAMES[1:])

    def test_a5_idle_cards_reclaim_between_wheel_and_plugin(self):
        self.env["UCM_SHARED_HBM_RESERVE_GIB"] = "8"
        self.a5_site()
        # A5 20261226: container gone and no PIDs on any card, but memory is still returning.
        free = [125541, 125641, 125634, 125644, 125612, 125642, 125617, 125610]
        partial = [17830, 18131, 18123, 18134, 18102, 18131, 125609, 125602]
        low = [11665, 14158, 13887, 13877, 13863, 13895, 13851, 13842]
        ids = [str(i) for i in range(8)]
        self.host.hardware["freeHBMmb"] = dict(zip(ids, free))
        self.host.release.side_effect = [dict(self.host.release.return_value, freeHBMmb=dict(zip(ids, values)))
                                         for values in (partial, low, free)]
        samples = [free] * 6 + [[13221, *low[1:]], [*free[:7], low[7]], free, free]
        with (patch("ascend_devices.subprocess.check_output", side_effect=map(idle_cards, samples)),
              patch.object(ascend_devices, "time") as timer):
            timer.monotonic.return_value = 0
            report = self.launch()
        self.assertEqual(self.calls, NAMES)
        cases = report["cases"]
        self.assertNotIn("hbmHandoff", cases["TC-02"])
        self.assertEqual(cases["TC-01"]["hbmHandoff"]["polls"], 1)
        self.assertEqual(len(cases["TC-01"]["hbmHandoff"]["targetMB"]), 6)
        handoff = cases["TC-03"]["hbmHandoff"]
        self.assertEqual((handoff["previousCase"], handoff["status"], handoff["polls"]), ("TC-01", "ready", 3))
        self.assertEqual(timer.sleep.call_count, 2)
        self.assertEqual(cases["TC-01"]["release"]["freeHBMmb"]["0"], low[0])
        self.assertEqual(report["sharedHbm"]["TC-03"]["freeMiB"], dict(zip(ids, free)))
        self.assertTrue(cases["TC-03"]["master"]["removed"])
        review = batch_view.review(self.folder, report)
        self.assertEqual((review["status"], review["functionalEvidence"], review["resourcesReleased"]),
                         ("verified", NAMES, NAMES))

    def test_reclaim_timeout_fails_only_the_case_still_short_of_memory(self):
        self.env["UCM_SHARED_HBM_RESERVE_GIB"] = "8"
        self.a5_site()
        low = [13221] * 8
        normal = [123000] * 8
        released = dict(self.host.release.return_value, freeHBMmb=dict.fromkeys(map(str, range(8)), low[0]))
        self.host.release.side_effect = [released, self.host.release.return_value]
        with (patch.object(ascend_devices, "time") as timer,
              patch("ascend_devices.subprocess.check_output",
                    side_effect=map(idle_cards, [normal] * 4 + [low] * 31 + [normal])),
              patch("sys.stderr", new_callable=io.StringIO) as log):
            timer.monotonic.return_value = 0

            def advance(delay):
                timer.monotonic.return_value += delay

            timer.sleep.side_effect = advance
            result = self.launch(2)
        self.assertEqual(self.calls, ["TC-02", "TC-03"])
        case = result["cases"]["TC-01"]
        self.assertEqual((case["phase"], case["hbmHandoff"]["status"]), ("preflight", "timeout"))
        self.assertEqual(case["hbmHandoff"]["elapsedSeconds"], 60)
        self.assertNotIn("hbmHandoff", result["cases"]["TC-03"])
        self.assertIn("13221 MB", case["error"])
        self.assertIn(case["error"], log.getvalue())
        self.assertNotIn("runId", case)
        self.assertEqual(batch_view.review(self.folder, result)["functionalEvidence"], self.calls)

    def test_shared_handoff_works_for_sglang_in_reverse_artifact_order_under_dsh(self):
        names = ["TC-04", "TC-05"]
        self.env["UCM_SHARED_HBM_RESERVE_GIB"] = "8"
        self.a5_site(names=names)
        self.site["mode"] = "dsh"
        normal = [123000] * 8
        low = [11000, *normal[1:]]
        release = self.host.release.return_value
        self.host.release.side_effect = [dict(release, freeHBMmb={**release["freeHBMmb"], "0": low[0]}), release]
        with (patch("ascend_devices.subprocess.check_output",
                    side_effect=map(idle_cards, [normal] * 3 + [low, normal, normal])),
              patch.object(ascend_devices, "time") as timer):
            timer.monotonic.return_value = 0
            report = self.launch()
        self.assertEqual(self.calls, names)
        handoff = report["cases"][names[1]]["hbmHandoff"]
        self.assertEqual(handoff["previousCase"], names[0])
        self.assertEqual(handoff["freeHBMmb"], {"0": normal[0]})
        self.assertEqual(handoff["polls"], 2)
        self.assertEqual(batch_view.review(self.folder, report)["resourcesReleased"], names)

    def test_prior_failure_and_missing_directory_do_not_merge_runs(self):
        real = workspace.prepare_case

        def prepare(folder, name):
            if name == "TC-02":
                raise OSError("unwritable")
            return real(folder, name)

        with patch.object(workspace, "prepare_case", side_effect=prepare):
            report = self.launch(2)
        self.assertEqual(self.calls, NAMES[1:])
        self.assertNotIn("TC-02", report["caseReports"])
        self.assertEqual(batch_view.review(self.folder, report)["functionalEvidence"], NAMES[1:])

    def test_per_case_sources_and_master_proof_are_required(self):
        import copy
        report = self.launch()
        for path, key, value in (
            (("sources",), "mooncake", report["sources"]["wheel"]),
            (("cases", "TC-03", "master"), "removed", False),
            (("cases", "TC-03", "master"), "keptAlive", False),
            (("instances", "TC-03"), "artifact", "wheel"),
            (("artifactPolicies", "mooncake"), "manifest_sha256", "a"*64),
            (("selection",), "businessDate", "20011122"),
        ):
            with self.subTest(path=path, key=key):
                damaged = copy.deepcopy(report)
                mapping = damaged
                for member in path:
                    mapping = mapping[member]
                mapping[key] = value
                self.assertEqual(batch_view.review(self.folder, damaged)["status"], "incomplete")
                with self.assertRaises(ValueError):
                    batch_view.input_evidence.verify(damaged, "TC-03", "mooncake")
        path = self.folder / "TC-03/report.json"
        path.write_bytes(b"{}")
        self.assertEqual(batch_view.review(self.folder, report)["status"], "incomplete")

    def test_invalid_wheel_channel_does_not_block_the_explicit_release(self):
        self.env["UCM_DAILY_WHEEL_CHANNEL"] = "nigtly"
        with patch.object(nightly_wheel, "select", side_effect=AssertionError("invalid origin")):
            result = self.launch(2)
        self.assertEqual(self.calls, ["TC-03"])
        self.assertEqual(result["artifactProvider"], "release")
        for name in NAMES[:2]:
            self.assertIn("UCM_DAILY_WHEEL_CHANNEL", result["cases"][name]["error"])
        self.assertEqual(batch_view.review(self.folder, result)["functionalEvidence"], ["TC-03"])

    def test_container_on_disjoint_cards_does_not_block(self):
        result = dict(cases={"prior": dict(release=dict(status="container-still-present"))},
                      instances={"prior": dict(devices="1,3")})
        runner = batch_cases.CaseRunner(self.host.root, result, {}, {}, None, False, None, None)
        with patch.object(ascend_devices, "container_present") as check:
            runner.check_handoff(dict(devices="0,2,10"))
        check.assert_not_called()

    def test_lingering_container_fences_overlap_across_input_groups(self):
        self.host.release.return_value = dict(status="container-still-present")
        with patch.object(ascend_devices, "container_present", side_effect=[True, OSError("docker")]) as check:
            report = self.launch(2)
        self.assertEqual(self.calls, NAMES[:1])
        first = report["cases"][NAMES[0]]
        self.assertEqual(check.call_count, 2)
        check.assert_called_with(first["runId"])
        self.assertIn(NAMES[0], report["cases"][NAMES[1]]["error"])
        for name in NAMES[1:]:
            self.assertEqual(report["cases"][name]["phase"], "preflight")
            self.assertNotIn("runId", report["cases"][name])

    def test_release_adapter_error_still_requires_a_container_check(self):
        self.host.release.side_effect = RuntimeError("probe")
        with patch.object(ascend_devices, "container_present", return_value=True) as check:
            report = self.launch(2)
        self.assertEqual(self.calls, NAMES[:1])
        self.assertEqual(report["cases"][NAMES[0]]["release"]["status"], "unknown")
        self.assertEqual(check.call_count, 2)

    def test_bad_timer_cannot_wait_or_dispatch(self):
        self.env.update(TRIGGER_UNIT="kvclient-daily.timer", UCM_DAILY_NIGHTLY_DISPATCH="1")
        valid = "f" * 32
        for invocation, age in ((valid, None), (valid, -1), (valid, 86401), ("", 1), ("invalid", 1)):
            with self.subTest(invocation=invocation, age=age), patch.object(batch_inputs, "Preparation") as prepare:
                self.env["INVOCATION_ID"] = invocation
                self.env["TRIGGER_TIMER_REALTIME_USEC"] = "" if age is None else str(int((self.start - age) * 1e6))
                result = self.launch(2)
                self.assertIn("300 秒", result["error"])
                self.assertEqual(result["executionOrder"], [])
                prepare.assert_not_called()
        self.assertFalse(self.calls)
        self.assertFalse(self.feed.calls)

    def test_release_needs_positive_container_receipt(self):
        self.host.release.side_effect = [
            dict(status="observed", containerRemoved=False),
            self.host.release.return_value, self.host.release.return_value]
        with patch.object(ascend_devices, "container_present", return_value=False):
            result = self.launch(2)
        self.assertEqual(self.calls, NAMES)
        self.assertEqual(result["cases"]["TC-02"]["phase"], "resource-release")
        self.assertEqual(batch_view.review(self.folder, result)["resourcesReleased"], NAMES[1:])


    def test_expiry_is_bounded_to_verified_sessions_and_independent_of_other_deletions(self):
        import retention
        report = self.launch()
        sessions = [Path(report["cases"][name]["session"]) for name in NAMES]
        root = self.layout.archive
        other = self.layout.work / "cache"
        downloads = set(p for p in other.rglob("*") if p.is_file())
        self.assertTrue(downloads)
        original = retention.shutil.rmtree

        def clean(path):
            if path == sessions[0]:
                raise PermissionError("busy")
            original(path)

        conflict = workspace.ensure(root / workspace.LEGACY / report["batch"])
        with patch("retention.time.time", return_value=time.time() + 3 * 86400):
            retention.expire(root, 1)
            self.assertTrue(all(p.is_dir() for p in sessions))
            conflict.rmdir()
            pending = dict(report, notification={"state": "pending"})
            nightly.save(self.folder / "summary.json", pending)
            retention.expire(root, 1)
            self.assertTrue(all(p.is_dir() for p in sessions))
            nightly.save(self.folder / "summary.json", report)
            with patch.object(retention.shutil, "rmtree", side_effect=clean):
                retention.expire(root, 1)
            self.assertEqual([p.exists() for p in sessions], [True, False, False])
            self.assertTrue(all(p.is_file() for p in downloads))
            self.assertTrue((self.folder / "summary.json").is_file())
            self.assertEqual(execution_archive.verify(self.folder, report), "verified")
            retention.expire(root, 1)
            self.assertFalse(sessions[0].exists())

    def test_archive_rejects_type_swaps_and_out_of_layout_copy(self):
        report = self.launch()
        self.assertEqual(execution_archive.verify(self.folder, dict(report, exclusive=1)), "incomplete")
        self.assertEqual(execution_archive.verify(self.folder, dict(report, archiveVersion=3.0)), "incomplete")
        self.assertEqual(batch_view.review(self.folder, dict(report, notification=["pending"]))["status"], "incomplete")
        misplaced = workspace.ensure(self.layout.archive / report["batch"])
        (misplaced / "execution.json").write_bytes((self.folder / "execution.json").read_bytes())
        self.assertEqual(execution_archive.verify(misplaced, report), "incomplete")
