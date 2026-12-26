"""A5 single-case contracts. All fixtures are synthetic. No device, engine or network needed."""
from concurrent.futures import Future
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import manual_trial
import matrix
import cache_evidence as evidence
import case_config
import case_evidence
import case_probe
import engine_adapters
import launch_case
import plans
import report_checks
import trial_budget
import trial_mooncake
from test_trial_budget import host

NAMES = ("TC-03", "TC-04", "TC-05")
IMAGE = "sha256:" + "f" * 64


def site(mode="script", environment="a5"):
    return plans.site_config(dict(version=2, environment=environment, mode=mode, resources={"exclusive": False}))


class A5Trial(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = site()

    def row(self, name):
        return {**self.cfg["defaults"], **self.cfg["cases"][name]}

    def test_isolated_direct_suite_does_not_change_regular_case(self):
        cfg = plans.site_config(dict(version=2, mode="script", environment="a5",
                                     suites=["sglang-direct"], resources={"exclusive": False}))
        self.assertEqual(cfg["errors"], {})
        self.assertEqual(cfg["enabled_cases"], ["TC-05"])
        row = cfg["cases"]["TC-05"]
        case = row["profile"]
        self.assertEqual(self.row("TC-05")["profile"]["model"], "GLM-5.3")
        self.assertEqual(case["model"], "DeepSeek-V4.1-Flash")
        self.assertEqual(case["connector"], "ucm")
        self.assertEqual(row["image"], "sglang-ucm")
        self.assertEqual(case["transfer_mode"], "direct_batch_write_layer_load")
        self.assertEqual(case["engine_options"]["attn_dp_size"], 8)
        self.assertEqual(case["checkpoint"]["num_hidden_layers"], 40)
        self.assertNotIn("SGLANG_HICACHE_MOONCAKE_REUSE_TE", row["launch_env"])
        self.assertEqual(row["launch_env"]["DEEPEP_HCCL_BUFFSIZE"], "1800")
        self.assertEqual(case["engine_options"], self.row("TC-04")["profile"]["engine_options"])
        self.assertEqual(case["acceptance"], self.row("TC-05")["profile"]["acceptance"])
        full = [f"direct-load:0:40:{i}:dp5:tp1" for i in range(40)]
        self.assertIsNone(evidence.callback_error(case, "readback", full))
        for bad in ([], full[:-1], full[1:] + [full[-1]], full + ["direct-io-error"],
                    [s.split(":dp")[0] for s in full],
                    [s.replace("dp5", "dp8") for s in full],
                    [s.replace("tp1", "tp8") for s in full],
                    [s.replace(":40:", ":78:") for s in full],
                    full[:20] + [s.replace("dp5", "dp6") for s in full[20:]]):
            self.assertIsNotNone(evidence.callback_error(case, "readback", bad))

    def test_direct_load_needs_all_local_ranks_per_replica(self):
        events = [f"direct-load:{r}:2:{layer}:dp{d}:tp2"
                  for d in (1, 3) for r in (0, 1) for layer in (0, 1)]
        self.assertTrue(evidence.complete_direct_load(events, 8, 2, 4))
        self.assertTrue(evidence.complete_direct_load(events[:4], 8, 2, 4))
        for bad in (events[:2] + events[-2:], events[:-1], events + ["direct-load:bad"]):
            self.assertFalse(evidence.complete_direct_load(bad, 8, 2, 4))
        for dp in (0, 3, 9, True):
            self.assertFalse(evidence.complete_direct_load(events, 8, 2, dp))

    def model(self, name, folder=None):
        row = self.row(name)
        path = folder or self.root / name
        path.mkdir(parents=True, exist_ok=True)
        case = row["profile"]
        ckpt = case["checkpoint"]
        text = {k: ckpt[k] for k in ("num_hidden_layers", "hidden_size")}
        model = {"model_type": case["model_type"]}
        if "text_model_type" in ckpt:
            model["text_config"] = dict(text, model_type=ckpt["text_model_type"])
        else:
            model.update(text)
        if name == "TC-04":
            model["quantization_config"] = {"quant_method": "fp8"}
        else:
            method = "W8A8_DYNAMIC" if name == "TC-05" else "W8A8_MXFP8"
            quant = {"model_quant_type": method, "layers.0.w.weight": method, "final.weight": "FLOAT"}
            (path / "quant_model_description.json").write_text(json.dumps(quant))
        (path / "config.json").write_text(json.dumps(model))
        (path / "tokenizer.json").write_text("{}")
        (path / "quant_model_weights.safetensors").write_bytes(b"stub")
        return path

    def test_profiles_keep_both_strategies_and_daily_scope(self):
        for mode in ("script", "dsh"):
            cfg = site(mode)
            self.assertEqual(cfg["enabled_cases"], ["TC-02"])
            self.assertEqual(cfg["mode"], mode)
            for name in NAMES:
                case = cfg["cases"][name]["profile"]
                self.assertEqual(case["tensor_parallel_size"], 8)
                self.assertEqual(case["npu_count"], 8)
                self.assertEqual(case["backend"], "FAKE")
                self.assertNotIn("image_recipe", case)
                self.assertIn("@sha256:", case["base_image"]["source"])
                self.assertEqual([x["id"] for x in case["workflow"]],
                                 ["download", "install", "start", "write", "restart", "readback"])
                self.assertIn("written_objects_read", case["acceptance"]["readback"])
        self.assertEqual(self.row("TC-04")["profile"]["transfer_mode"], "direct_prefetch")
        self.assertEqual(self.row("TC-05")["profile"]["transfer_mode"], "direct_batch_write_layer_load")
        for name in ("TC-04", "TC-05"):
            base = self.row(name)["profile"]["base_image"]
            self.assertEqual(base["id"], "sha256:9991f8099c5ba8a52c6f87f162e734f4c0c57ebf91cd4f4c3b111d84f0fe8315")
            self.assertTrue(base["source"].endswith(
                "@sha256:5e773cc08df40d154ad91a36d428826f189ffa4754d05c1ee0f480a8aa081d60"))
        a2 = site(environment="a2")
        for name in NAMES:
            self.assertNotIn("weight_format", a2["cases"][name]["profile"])
        self.assertNotIn("transfer_mode", a2["cases"]["TC-04"]["profile"])

    def test_only_opted_in_images_keep_their_entrypoint_in_both_modes(self):
        inputs = dict(UCM_ASCEND_INIT="1", UCM_DAILY_WHEEL_BASE="https://example.org/wheel",
                      UCM_DAILY_MOONCAKE_BASE="https://example.org/plugin",
                      UCM_DAILY_MC_SHA="c" * 40, UCM_DAILY_SDK_SHA="d" * 40)
        for mode in ("script", "dsh"):
            cfg = site(mode)
            for name, row in cfg["cases"].items():
                effective = {**cfg["defaults"], **row, "mooncake": "/tmp/mooncake.json"}
                env = matrix.case_environment(name, effective, inputs)
                if name in ("TC-04", "TC-05"):
                    self.assertEqual(env["UCM_ASCEND_INIT"], "image")
                    self.assertEqual(row["launch_env_source"]["UCM_ASCEND_INIT"], "engine")
                else:
                    self.assertNotIn("UCM_ASCEND_INIT", env)
        row = dict(self.row("TC-04"), mooncake="/tmp/mooncake.json")
        for bad in ("bash", "image -c", "IMAGE", True):
            with self.subTest(value=bad), self.assertRaisesRegex(ValueError, "launch_env"):
                matrix.case_environment("TC-04", dict(row, launch_env={"UCM_ASCEND_INIT": bad}), inputs)

    def test_moe_buffer_is_separate_from_default_and_scoped_to_the_profile(self):
        key = "DEEPEP_HCCL_BUFFSIZE"
        inputs = {key: "3000", "HCCL_BUFFSIZE": "512",
                  "UCM_DAILY_WHEEL_BASE": "https://example.org/wheel",
                  "UCM_DAILY_MOONCAKE_BASE": "https://example.org/plugin",
                  "UCM_DAILY_MC_SHA": "c" * 40, "UCM_DAILY_SDK_SHA": "d" * 40}
        for mode in ("script", "dsh"):
            cfg = site(mode)
            for name, row in cfg["cases"].items():
                effective = {**cfg["defaults"], **row, "mooncake": "/tmp/mooncake.json"}
                env = matrix.case_environment(name, effective, inputs)
                if name == "TC-04":
                    self.assertEqual((env["HCCL_BUFFSIZE"], env[key]), ("256", "1800"))
                    self.assertEqual(row["launch_env_source"][key], "profile")
                else:
                    self.assertNotIn(key, env)
        self.assertEqual(inputs[key], "3000")
        row = dict(self.row("TC-04"), mooncake="/tmp/mooncake.json")
        for bad in ("0", "-1", "1800m", "20\n", "9; exit", True):
            with self.subTest(value=bad), self.assertRaisesRegex(ValueError, "launch_env"):
                matrix.case_environment("TC-04", dict(row, launch_env={key: bad}), inputs)

    def test_imported_sglang_base_needs_no_tag_or_registry_download(self):
        for name in ("TC-04", "TC-05"):
            base = self.row(name)["profile"]["base_image"]
            meta = {"Id": base["id"], "Architecture": "arm64", "Os": "linux",
                    "Config": {}, "RepoTags": None}
            with self.subTest(name=name), patch.object(
                manual_trial.subprocess, "check_output", return_value=json.dumps([meta]).encode()
            ) as inspect, patch.object(manual_trial.trial_image, "load_public_base") as download:
                actual = manual_trial.prepare_base(self.root / "image-cache", base["id"], base["source"])
                self.assertEqual(actual, meta)
                self.assertEqual(inspect.call_count, 1)
                self.assertEqual(inspect.call_args.args[0], ["docker", "image", "inspect", base["id"]])
                download.assert_not_called()

    def test_model_identity_and_missing_quant_descriptor(self):
        for name in NAMES:
            with self.subTest(name=name):
                row = self.row(name)
                path = self.model(name)
                case = case_config.resolve(name, str(path), row["devices"], 8, profile=row["profile"])
                case_config.checkpoints.verify(row["profile"], case)
                if name != "TC-04":
                    self.assertRegex(case["quantization_description_sha256"], "^[a-f0-9]{64}$")
                    (path / "quant_model_description.json").write_text('{"model_quant_type":"W8A8_DYNAMIC"}')
                else:
                    d = json.loads((path / "config.json").read_text())
                    d["quantization_config"] = {"quant_method": "int4"}
                    (path / "config.json").write_text(json.dumps(d))
                with self.assertRaises(ValueError):
                    case_config.resolve(name, str(path), row["devices"], 8, profile=row["profile"])

    def test_nested_weights_and_flash_mixup(self):
        flash = self.model("TC-03", self.root / "GLM-5.3-Flash" / "snapshot")
        full = self.model("TC-05", self.root / "GLM-5.3" / "snapshot")
        with patch.object(manual_trial.preflight, "mount_dir", side_effect=Path):
            self.assertEqual(manual_trial.checkpoint(self.root, self.row("TC-03")), flash.resolve())
            self.assertEqual(manual_trial.checkpoint(self.root, self.row("TC-05")), full.resolve())
            with self.assertRaises(ValueError):
                manual_trial.checkpoint(flash, self.row("TC-05"))
            self.model("TC-03", self.root / "copy")
            with self.assertRaisesRegex(ValueError, "2 "):
                manual_trial.checkpoint(self.root, self.row("TC-03"))

    def test_missing_default_only_uses_a_unique_valid_model_snapshot(self):
        for name in ("TC-03", "TC-05"):
            row = self.row(name)
            default = self.root / Path(row["model"]).name
            row["model"] = str(default)
            model = self.root / row["profile"]["model"]
            valid = self.model(name, model / "vendor" / default.name)
            with patch.object(manual_trial.preflight, "mount_dir", side_effect=Path):
                self.assertEqual(manual_trial.trial_checkpoint(row, None), valid.resolve())
                with self.assertRaises(ValueError):
                    manual_trial.trial_checkpoint(row, default)
                with self.assertRaises(ValueError):
                    manual_trial.trial_checkpoint(dict(row, model_source="site.models.explicit"), None)
                self.model(name, model / "copy")
                with self.assertRaisesRegex(ValueError, "2 "):
                    manual_trial.trial_checkpoint(row, None)
                default.mkdir()
                with self.assertRaisesRegex(ValueError, "config.json"):
                    manual_trial.trial_checkpoint(row, None)
                self.assertEqual(manual_trial.trial_checkpoint(row, valid), valid.resolve())

    def test_budget_replay_is_engine_specific(self):
        for name in NAMES:
            with self.subTest(name=name):
                row = self.row(name)
                free = [122000] * 8
                free[5] = 112000
                result = trial_budget.choose(host(free), row, 8)
                self.assertLessEqual(result["budgetMiB"] + 8192, min(free))
                item = trial_budget.replay(row, result)
                flag = "--gpu-memory-utilization" if name == "TC-03" else "--mem-fraction-static"
                self.assertEqual(trial_budget.npu_policy.arguments(item["profile"]),
                                 [flag, str(result["utilization"])])
                with self.assertRaises(ValueError):
                    trial_budget.replay(row, dict(result, utilization=.99))
        with self.assertRaises(ValueError):
            trial_budget.choose(host([76000] * 8), self.row("TC-05"), 8)

    def test_sglang_budget_and_balance_follow_free_not_total_memory(self):
        row = self.row("TC-04")
        result = trial_budget.choose(host([76800] * 8), row, 8)
        self.assertEqual(result["utilization"], .8)
        self.assertEqual(result["budgetMiB"], 60 * 1024)
        bound = trial_budget.bind(row, result)
        devices = trial_budget.ascend_devices
        before = devices.device_snapshot(host([76800] * 8), bound)
        after = dict(before, status="observed", containerRemoved=True)
        policy = bound["profile"]["npu_policy"]
        self.assertTrue(devices.valid_observations(before, after, bound["devices"].split(","), policy,
                                                    bound["min_free_hbm_mb"]))
        uneven = [110000] * 7 + [97000]
        with self.assertRaisesRegex(ValueError, "不均衡"):
            trial_budget.choose(host(uneven), row, 8)
        with self.assertRaisesRegex(ValueError, "不均衡"):
            devices.device_snapshot(host(uneven), bound)
        with self.assertRaisesRegex(ValueError, "用例下限"):
            trial_budget.choose(host([105000] * 8), self.row("TC-05"), 8)
        trial_budget.choose(host([110000] * 8), self.row("TC-05"), 8)
        trial_budget.choose(host(uneven), self.row("TC-03"), 8)

    def test_direct_store_snapshot_belongs_to_this_phase_and_session(self):
        import fake_store
        profile = self.row("TC-05")["profile"]
        out = self.root / "output"
        out.mkdir()
        config = self.root / "source.yaml"
        cfg = {"ucm_connectors": [{"ucm_connector_config": {
            "store_pipeline": "ASU", "asu_mode": "client", "asu_trans_provider_backend": "fake"}}]}
        config.write_text(json.dumps(cfg))
        spec = self.root / "case.json"
        spec.write_text(json.dumps(profile))
        for phase in ("write-engine", "readback-engine"):
            saved = out / f"{phase}-ucm.yaml"
            transfer = fake_store.prepare(config, saved, spec, str(out / "cache"))
            argv = launch_case.command(dict(profile, model_path="/models/daily"), out, "18081", transfer, {})
            argv_file = out / f"{phase}-argv.json"
            argv_file.write_text(json.dumps(argv))
        case_evidence.verify_store(self.root, profile)
        original = saved.read_bytes()
        for field, bad in (("asu_fake_backend_path", "another"), ("storage_backends", "another"),
                           ("asu_fake_backend_complete_immediately", True), ("asu_trans_provider_backend", "real")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                saved.write_bytes(original)
                cfg = plans.read(saved)
                cfg["ucm_connectors"][0]["ucm_connector_config"][field] = bad
                saved.write_text(json.dumps(cfg))
                case_evidence.verify_store(self.root, profile)
        saved.write_bytes(original)
        argv_file.write_bytes((out / "write-engine-argv.json").read_bytes())
        with self.assertRaisesRegex(ValueError, "Direct Linker"):
            case_evidence.verify_store(self.root, profile)

    def test_closed_engine_options(self):
        for profile, option in (("TC-03", {"kv_cache_dtype": "auto"}),
                                ("TC-04", {"ep_size": 7}), ("TC-04", {"attn_dp_size": True}),
                                ("TC-04", {"ep_size": 4}), ("TC-04", {"moe_a2a_backend": "unknown"}),
                                ("TC-04", {"moe_a2a_backend": "deepep"}),
                                ("TC-04", {"moe_ascend_ops_config": '{"prefill":"allgather"}'}),
                                ("TC-04", {"moe_ascend_ops_config": {"prefill": "invalid", "decode": "low_latency"}}),
                                ("TC-04", {"moe_ascend_ops_config": {"prefill": "allgather", "decode": "invalid"}}),
                                ("TC-04", {"moe_ascend_ops_config": {"prefill": "allgather", "decode": "low_latency",
                                                                   "extra": "--override"}}),
                                ("TC-04", {"speculative_num_draft_tokens": 2}),
                                ("TC-05", {"trust_remote_code": True}), ("TC-05", {"device": "cpu"})):
            case = self.row(profile)["profile"]
            with self.subTest(option=option), self.assertRaises(ValueError):
                engine_adapters.validate_launch(dict(case, engine_options={**case["engine_options"], **option}))

    def test_sglang_text_loading_is_an_explicit_profile_choice(self):
        for mode in ("script", "dsh"):
            cases = site(mode)["cases"]
            for name, row in cases.items():
                tokens = engine_adapters.engine_options(row["profile"])
                self.assertEqual(tokens.count("--language-model-only"), int(name == "TC-04"))
            other = cases["TC-05"]["profile"]
            # No dependency on case ID, model or connector in the option renderer.
            for key in ("language_model_only", "disable_multimodal"):
                profile = dict(other, engine_options={key: True})
                self.assertEqual(engine_adapters.engine_options(profile), ["--" + key.replace("_", "-")])
            for invalid in ("true", 1, None):
                with self.assertRaisesRegex(ValueError, "language_model_only"):
                    engine_adapters.engine_options(dict(other, engine_options={"language_model_only": invalid}))

    def test_moe_backend_follows_the_engine_profile_in_both_modes(self):
        for mode in ("script", "dsh"):
            cases = site(mode)["cases"]
            profile = cases["TC-04"]["profile"]
            tokens = engine_adapters.engine_options(profile)
            self.assertEqual(tokens[tokens.index("--moe-a2a-backend") + 1], "ascend_ops")
            self.assertEqual(json.loads(tokens[tokens.index("--moe-ascend-ops-config") + 1]),
                             {"prefill": "allgather", "decode": "low_latency"})
            self.assertEqual(tokens[tokens.index("--speculative-algorithm") + 1], "DSPARK")
            self.assertEqual(tokens[tokens.index("--ep-size") + 1], "8")
            other = cases["TC-05"]["profile"]
            self.assertNotIn("--moe-a2a-backend", engine_adapters.engine_options(other))
            backend = {"moe_a2a_backend": "deepep"}
            self.assertEqual(engine_adapters.engine_options(dict(other, engine_options=backend)),
                             ["--moe-a2a-backend", "deepep"])
            self.assertEqual(engine_adapters.engine_options(dict(other, engine_options=profile["engine_options"])),
                             tokens)

    def test_both_launch_commands_and_transfer_tampering(self):
        for name in NAMES:
            row = self.row(name)
            profile = row["profile"]
            run = self.root / name
            session = run / "output"
            session.mkdir(parents=True)
            plugin = session / "plugin.so"
            plugin.write_bytes(b"test")
            mc = session / "master.json"
            mc.write_text(json.dumps(dict(master_server_address="127.0.0.1:5555", local_buffer_size=8192)))
            for phase in ("write", "readback"):
                env = {"MC_EXTERNAL_STORE_PLUGIN": str(plugin), "UCM_MOONCAKE_CONFIG": str(mc)}
                transfer = {"kv_connector_extra_config": {"UCM_CONFIG_FILE": str(session / "ucm.yaml")}}
                args = launch_case.command(dict(profile, model_path="/models/daily"), session, "18081", transfer, env)
                self.assertEqual(env["ENABLE_UCM_PATCH"], "1" if name == "TC-05" else "0")
                if name == "TC-03":
                    flag = "--kv-transfer-config"
                    self.assertEqual(env["VLLM_ASCEND_KVPOOL_RANGE_DEBUG"], "1")
                    transfer = json.loads(args[args.index(flag) + 1])
                    self.assertEqual(transfer["kv_connector"], "AscendStoreConnector")
                    self.assertTrue(transfer["kv_connector_extra_config"]["use_layerwise"])
                else:
                    self.assertEqual(env["DAILY_IO_EVENTS"], str(session / "callbacks.log"))
                    flag = "--unified-cache-external-linker-config"
                    self.assertNotIn("--enable-hierarchical-cache", args)
                    linker = json.loads(args[args.index(flag)+1])
                    if name == "TC-04":
                        self.assertEqual(args.count("--language-model-only"), 1)
                        self.assertNotIn("--disable-multimodal", args)
                        self.assertNotIn("--language-only", args)
                        self.assertEqual(args[args.index("--moe-a2a-backend")+1], "ascend_ops")
                        self.assertEqual(args[args.index("--moe-ascend-ops-config")+1],
                                         '{"decode":"low_latency","prefill":"allgather"}')
                        self.assertEqual(linker["load_mode"], "prefetch")
                        self.assertEqual(linker["linker_extra_config"]["load_mode"], "prefetch")
                        self.assertEqual(linker["prefetch_policy"], "wait_complete")
                        self.assertIn("client.namespace_value_sizes=default:4096", (session / "kvclient.conf").read_text())
                    else:
                        self.assertEqual(linker["load_mode"], "layer_wise")
                        self.assertIn("modelslim", args)
                argv = session / (phase + "-engine-argv.json")
                argv.write_text(json.dumps(args))
            case_evidence.verify_engine_args(run, profile)
            if name == "TC-04":
                for which in ("write", "readback"):
                    path = session / (which + "-engine-argv.json")
                    original = path.read_text()
                    for source, alt in (("--language-model-only", "--disable-multimodal"),
                                        ("ascend_ops", "deepep"), ("allgather", "alltoallv")):
                        path.write_text(original.replace(source, alt))
                        with self.assertRaises(ValueError):
                            case_evidence.verify_engine_args(run, profile)
                    path.write_text(original)
            args[args.index(flag)+1] = "{}"
            argv.write_text(json.dumps(args))
            with self.assertRaises(ValueError):
                case_evidence.verify_engine_args(run, profile)

    def ranges(self, first):
        rows = [dict(event="range", layer_id=i, key_count=2, requested_bytes=[16, 32],
                     direction="save" if first else "load", results=[16, 32]) for i in (0, 1)]
        if first:
            rows.append(dict(event="commit", layer_id=1, key_count=2, results=[0, 0]))
        return "".join("[Worker] [KVPOOL_RANGE_DEBUG] " + json.dumps(r) + "\n" for r in rows)

    def test_layerwise_requires_multiple_results_and_successful_commit(self):
        case = self.row("TC-03")["profile"]
        raw = self.ranges(True)
        self.assertIsNone(evidence.callback_error(case, "write", evidence.range_events(raw)))
        rows = raw.splitlines()
        unrelated = rows[-1].replace('"layer_id": 1', '"layer_id": 9')
        bad_count = rows[-1].replace('"key_count": 2', '"key_count": 1').replace("[0, 0]", "[0]")
        for bad in ("\n".join([*rows[:-1], unrelated]), "\n".join([*rows[:-1], bad_count]),
                    raw + rows[-1], "\n".join([rows[-1], *rows[:-1]])):
            self.assertIn("range-error", evidence.range_events(bad))
        for bad in (raw.splitlines()[0], "\n".join(raw.splitlines()[:2]),
                    raw.replace("[0, 0]", "[0, -1]"), raw.replace("results\": [16", "results\": [15"),
                    raw.replace('"layer_id": 1', '"layer_id": 0'), raw + "[KVPOOL_RANGE_DEBUG] {"):
            self.assertTrue(evidence.callback_error(case, "write", evidence.range_events(bad)))
        self.assertTrue(evidence.callback_error(case, "readback", evidence.range_events(raw)))

    def test_mooncake_only_completed_full_transfers_are_counted(self):
        class Direct:
            load_mode = "prefetch"

            def __init__(self):
                self.storage = SimpleNamespace(batch_set_v2=self.write)

            def write(self, transfers, extra_info):
                if isinstance(self.results, Exception):
                    raise self.results
                return self.results

            def prefetch(self, transfers):
                return self.task

            def pop_completed_offload(self):
                return self.saved

        log = self.root / "events"
        path = ROOT / "tasks/daily/daily_mooncake_linker.py"
        module = "sglang.srt.mem_cache.storage.mooncake_store.mooncake_direct_linker"
        with patch.dict(sys.modules, {module: SimpleNamespace(MooncakeDirectLinker=Direct)}), \
                patch.dict(os.environ, DAILY_IO_EVENTS=str(log)):
            obj = runpy.run_path(str(path))["DailyMooncakeLinker"]()
            obj.stats = {"offload": 0}
            obj.saved = False
            self.assertFalse(obj.pop_completed_offload())
            for finish in (lambda task: task.cancel(), lambda task: task.set_result(False),
                           lambda task: task.set_exception(RuntimeError())):
                obj.task = Future()
                self.assertIs(obj.prefetch([1]), obj.task)
                finish(obj.task)
            failed = log.read_text().splitlines()
            self.assertEqual(failed, ["prefetch-save-error"] + ["prefetch-load-error"] * 3)
            log.unlink()
            obj.task = None
            self.assertIsNone(obj.prefetch([1]))
            obj.saved = True
            self.assertTrue(obj.pop_completed_offload())
            self.assertFalse(log.exists(), "A non-owner can acknowledge a no-op offload")
            obj.stats["offload"] = 1
            self.assertTrue(obj.pop_completed_offload())
            self.assertTrue(obj.pop_completed_offload())
            self.assertFalse(log.exists(), "SGLang can count an empty offload as successful")
            batch = [SimpleNamespace(name="kv", keys=["a", "b"]), SimpleNamespace(name="index", keys=["i"])]
            for obj.results in ({}, {"kv": [True, True]}, {"kv": [True], "index": [True]},
                                {"kv": [True, True], "index": [False]}, {"kv": [], "index": [True]}):
                self.assertIs(obj.storage.batch_set_v2(batch, None), obj.results)
                self.assertEqual(log.read_text().splitlines(), ["prefetch-save-error"])
                log.unlink()
            obj.results = RuntimeError("injected write failure")
            with self.assertRaisesRegex(RuntimeError, "injected write failure"):
                obj.storage.batch_set_v2(batch, None)
            self.assertEqual(log.read_text().splitlines(), ["prefetch-save-error"])
            log.unlink()
            obj.results = {"kv": [True, True], "index": [True]}
            self.assertIs(obj.storage.batch_set_v2(batch, extra_info=None), obj.results)
            obj.task = Future()
            obj.prefetch([1])
            self.assertEqual(log.read_text().splitlines(), ["prefetch-save"])
            obj.task.set_result(True)
            self.assertEqual(log.read_text().splitlines(), ["prefetch-save", "prefetch-load"])
            case = self.row("TC-04")["profile"]
            for stage, event in (("write", "prefetch-save"), ("readback", "prefetch-load")):
                callbacks = [event, event + "-error"]
                self.assertTrue(evidence.callback_error(case, stage, callbacks))
                checks, _ = evidence.assess(case, stage, {}, "", callbacks, ["x.bin"], self.root)
                self.assertFalse(checks["no_cache_errors"])

    def test_no_local_hit_or_partial_rank_can_pass(self):
        plugin = self.root / "runtime/plugin/lib/libkvclient_mooncake_plugin.so"
        logs = "Initialized external store: " + str(plugin)
        case = self.row("TC-04")["profile"]
        checks, missing = evidence.assess(case, "readback", {evidence.PREFETCH: 9}, logs,
                                          [], ["x.bin"], self.root / "cache")
        self.assertTrue(missing)
        self.assertFalse(checks["external_prefetch_observed"])
        case = self.row("TC-05")["profile"]
        full = [f"direct-load:{r}:78:{i}" for r in range(8) for i in range(78)]
        self.assertIsNone(evidence.callback_error(case, "readback", full))
        for phase, events in (("write", ["direct-save"]), ("readback", full)):
            callbacks = ["direct-io-error", *events]
            self.assertIsNotNone(evidence.callback_error(case, phase, callbacks))
            checks, _ = evidence.assess(case, phase, {}, "", callbacks, ["cold.bin"], self.root)
            self.assertFalse(checks["no_cache_errors"])
        for bad in (full[:-1], full[78:], [f"direct-load:{r}:2:{i}" for r in range(8) for i in range(2)]):
            self.assertIsNotNone(evidence.callback_error(case, "readback", bad))

    @unittest.skipUnless(sys.platform.startswith("linux"), "real inotify requires Linux")
    def test_answer_and_io_replay_with_real_files(self):
        for name in NAMES:
            case = self.row(name)["profile"]
            output = self.root / name
            cache = output / "cache"
            cache.mkdir(parents=True)
            plugin = output / "runtime/plugin/lib/libkvclient_mooncake_plugin.so"
            logs = ("Initialized external store: " + str(plugin) if name != "TC-05" else
                    f"AsuStore::TransProviderBackend to fake. AsuStore::FakeBackendPath to {cache}.")
            payloads = []
            for phase in ("write", "readback"):
                out = output / phase
                out.mkdir()
                (output / (phase + "-engine.log")).write_text(logs + "\n")
                key = cache / "cold.bin"
                first = phase == "write"

                def response(req, timeout):
                    if req.data is None:
                        return io.BytesIO(f"{evidence.EXTERNAL} {len(payloads)}".encode())
                    payloads.append(req.data)
                    if first:
                        key.write_bytes(b"data")
                    else:
                        key.read_bytes()
                    if name == "TC-05":
                        events = ["direct-save"] if first else [
                            f"direct-load:{r}:78:{i}" for r in range(8) for i in range(78)]
                    elif name == "TC-03":
                        with (output / (phase + "-engine.log")).open("a") as stream:
                            stream.write(self.ranges(first))
                        events = []
                    else:
                        events = ["prefetch-save" if first else "prefetch-load"]
                    with (output / "callbacks.log").open("a") as stream:
                        stream.write("\n".join(events) + "\n")
                    return io.BytesIO(b'{"choices":[{"message":{"content":"Shanghai"}}]}')

                with patch.object(case_probe, "build_opener") as opener, redirect_stdout(io.StringIO()):
                    opener.return_value.open.side_effect = response
                    self.assertEqual(case_probe.run(case, out, cache, output, "http://localhost"), 0)
            self.assertEqual(payloads[0], payloads[1])
            report_checks.verify_assertions(output, name, case)
            audit = output / "readback/io.json"
            self.assertEqual(json.loads(audit.read_text())["objects"], ["cold.bin"])
            audit.write_text(json.dumps({"objects": ["cold.bin"], "callbacks": []}))
            with self.assertRaisesRegex(ValueError, "callbacks"):
                report_checks.verify_assertions(output, name, case)
