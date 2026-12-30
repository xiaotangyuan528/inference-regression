"""Exercise the A2 station and its isolated trial without a driver, a gateway or downloaded weights."""
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts/daily"), str(ROOT / "tasks/daily")]
import assembly
import case_config
import case_evidence
import checkpoints
import connector_adapters
import engine_adapters
import fake_store
import inspect_models
import nightly
import nightly_timer
import npu_policy
import plans
import preflight
import run_options
import safetensor_files
import tc02_site

DAILY = ROOT / "config/a2-site.json"
SITE = ROOT / "config/trials/a2-modelslim.json"
IDS = ["TC-01", "TC-02", "TC-03", "TC-04"]
SHARD = "quant_model_weights-00001-of-00001.safetensors"
INDEX = "quant_model_weights.safetensors.index.json"
DESC = "quant_model_description.json"


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf8")


def shard(path, tensors):
    header = {}
    offset = 0
    for name, (dtype, shape) in tensors.items():
        size = shape[0] * shape[1] * (4 if dtype == "F32" else 1)
        header[name] = dict(dtype=dtype, shape=shape, data_offsets=[offset, offset + size])
        offset += size
    raw = json.dumps(header).encode()
    with path.open("wb") as stream:
        stream.write(len(raw).to_bytes(8, "little") + raw)
        stream.truncate(stream.tell() + offset)


def checkpoint(root, profile):
    spec = profile["checkpoint"]
    layers = spec["num_hidden_layers"]
    deepseek = spec["text_model_type"] == "deepseek_v41_text"
    text = dict(model_type=spec["text_model_type"], hidden_size=spec["hidden_size"],
                num_hidden_layers=layers, first_k_dense_replace=0 if deepseek else 3,
                n_routed_experts=1)
    desc = dict(model_quant_type="W8A8_DYNAMIC", optional={})
    for i in range(layers + int(not deepseek)):  # GLM has a prediction layer after the main stack.
        prefix = f"layers.{i}.ffn" if deepseek else f"model.language_model.layers.{i}.mlp"
        for part in (("w1", "w2", "w3") if deepseek else ("gate_proj", "up_proj", "down_proj")):
            if i < text["first_k_dense_replace"]:
                desc[f"{prefix}.{part}.weight"] = "W8A8_DYNAMIC"
            else:
                for suffix in ("weight", "weight_scale", "weight_offset", "scale_bias"):
                    desc[f"{prefix}.experts.0.{part}.{suffix}"] = "W4A8_DYNAMIC"
    main = {k: ("I8", [1, 1]) for k in desc if "." in k}
    mapping = dict.fromkeys(main, SHARD)
    shard(root / SHARD, main)
    if deepseek:
        key = "layers.1.engram.embed"
        text.update(engram_layer_ids=[1], engram_num_embeddings=[3], engram_head_dim=32)
        desc[key + ".quant_type"] = "INT8_SYM"
        module = dict(format="int8_sym", weight_dtype="I8", weight_shape=[3, 32], scale_dtype="F8_E8M0",
                      group_size=32, axis=1, layout="row_major", scale_shape=[3, 1], scale_suffix="scale")
        desc["optional"]["embedding_storage"] = dict(version=2, modules={key: module})
        aux = {key + ".weight": ("I8", [3, 32]), key + ".scale": ("F8_E8M0", [3, 1])}
        mapping.update(dict.fromkeys(aux, "engram.safetensors"))
        shard(root / "engram.safetensors", aux)
    else:
        desc["is_rot_used"] = True
        desc["optional"]["quarot"] = {"rotation_map": {"global_rotation": "optional/quarot.safetensors"}}
        (root / "optional").mkdir()
        shard(root / "optional/quarot.safetensors", {"global_rotation": ("F32", [text["hidden_size"]] * 2)})
        mapping["rot.weight"] = "rot.safetensors"
        shard(root / "rot.safetensors", {"rot.weight": ("I8", [1, 1])})
    save(root / "config.json", dict(model_type=profile["model_type"], text_config=text))
    save(root / "tokenizer.json", {})
    save(root / DESC, desc)
    save(root / INDEX, dict(weight_map=mapping))


class A2Profiles(unittest.TestCase):
    def setUp(self):
        self.site = plans.read(SITE)
        self.cfg = plans.site_config(self.site)

    def test_default_station_reuses_trial_bindings_without_changing_other_entry_points(self):
        cfg = plans.site_config(tc02_site.new_site(DAILY))
        self.assertEqual((cfg["mode"], cfg["execution_order"], cfg["enabled_cases"]), ("script", "assigned", IDS))
        self.assertFalse(cfg["defaults"]["exclusive"])
        self.assertFalse(plans.profile_set(cfg)["trial_only"])
        self.assertEqual(cfg["cases"], self.cfg["cases"])
        self.assertEqual(cfg["artifacts"], self.cfg["artifacts"])
        self.assertNotEqual(plans.identities(cfg, b"")["deploymentSha256"],
                            plans.identities(self.cfg, b"")["deploymentSha256"])
        with patch.dict(os.environ, clear=True):
            for environment in ("a2", "a5"):
                os.environ["UCM_INSTALL_ENVIRONMENT"] = environment
                bootstrap = tc02_site.site_template()
                self.assertNotIn("profile_set", bootstrap)
                self.assertEqual(tc02_site.bootstrap_case(bootstrap)[0], "TC-02")
        with patch.object(preflight, "SITE", ROOT / "nonexistent"):
            probe = inspect_models.configuration("a2", enabled=True)
            self.assertEqual(probe["cases"], cfg["cases"])
            override = inspect_models.configuration("a2", model_root="/change", enabled=True)
            self.assertEqual(override["enabled_cases"], IDS)
            self.assertTrue(all(override["cases"][k]["model"].startswith("/change/") for k in IDS))
        with patch.object(preflight, "SITE", ROOT / "config/single-image-site.json"):
            self.assertEqual(inspect_models.configuration("a2", enabled=True)["enabled_cases"], ["TC-02"])
        selection = run_options.Selection(cases=("TC-02",))
        self.assertTrue(nightly.site_options(selection, DAILY, DAILY.read_bytes(), {}).trial)
        self.assertEqual(selection.configure(DAILY, DAILY.read_bytes())["enabled_cases"], ["TC-02"])

    def test_trial_alias_must_reference_a_concrete_set_without_overrides(self):
        env = plans.read(ROOT / "environments/a2.yaml")
        spec = {"environment": "a2", "profile_set": "trial"}
        for trial in ({"trial_of": "trial"}, {"trial_of": "missing"}, {"trial_of": []},
                      {"trial_of": self.site["profile_set"]},
                      {"trial_of": "modelslim-w4a8-daily", "trial_only": False}):
            env["profile_sets"]["trial"] = trial
            with self.subTest(trial=trial), self.assertRaisesRegex(ValueError, "profile_set"):
                plans.profile_set(spec, env)
        env["profile_sets"]["modelslim-w4a8-daily"]["trial_only"] = 0
        with self.assertRaisesRegex(ValueError, "profile_set"):
            plans.profile_set(self.site, env)

    def test_formal_install_and_timer_validate_all_inputs_and_only_the_intended_channel(self):
        cfg = plans.load(DAILY)
        channel = {"UCM_DAILY_WHEEL_CHANNEL": "nightly"}
        with self.assertRaisesRegex(ValueError, "--nightly"):
            tc02_site.verify_install_pins({}, cfg)
        with self.assertRaisesRegex(ValueError, "Nightly"):
            tc02_site.validate_nightly_scope(cfg, dict(channel, UCM_DAILY_REPLAY_WHEEL="0.1.0rc4"))
        with patch.dict(os.environ, {"UCM_INSTALL_NIGHTLY": "1"}, clear=True), \
                patch.object(tc02_site, "check_outputs"), patch.object(preflight, "hardware", return_value={}), \
                patch.object(preflight, "check_model", side_effect=preflight.Problems(["missing weights"])):
            for call, args in ((tc02_site.site_inputs, (DAILY,)), (tc02_site.validate_nightly_scope, (cfg, channel))):
                with self.subTest(call=call.__name__), self.assertRaises(preflight.Problems) as caught:
                    call(*args)
                for name in IDS:
                    self.assertIn(name + " missing weights", str(caught.exception))
                    self.assertIn("images." + cfg["cases"][name]["image"], str(caught.exception))
        with patch.object(tc02_site, "check_outputs"), patch.object(preflight, "inspect") as inspect:
            policies = tc02_site.validate_nightly_scope(cfg, channel)
            self.assertEqual([c.args[1] for c in inspect.call_args_list], IDS)
            self.assertEqual(policies["wheel"]["source"], "nightly")
            self.assertEqual(policies["mooncake"]["master"], "managed")

    def test_explicit_trial_preserves_defaults_and_assertions(self):
        default = plans.site_config(plans.read(ROOT / "config/single-image-site.json"))
        self.assertEqual(default["enabled_cases"], ["TC-02"])
        self.assertEqual(default["cases"]["TC-02"], self.cfg["cases"]["TC-02"])
        self.assertEqual(default["cases"]["TC-02"]["min_free_hbm_mb"], 58000)
        self.assertEqual(connector_adapters.contract(default["cases"]["TC-04"]["profile"]).collector, "hicache")
        self.assertEqual(self.cfg["enabled_cases"], IDS)
        self.assertEqual(self.cfg["execution_order"], "assigned")
        legacy = plans.site_config({k: v for k, v in self.site.items() if k != "profile_set"})
        before, after = (plans.identities(cfg, b"") for cfg in (legacy, self.cfg))
        self.assertEqual(before["caseDefinitionsSha256"], after["caseDefinitionsSha256"])
        self.assertNotEqual(before["deploymentSha256"], after["deploymentSha256"])
        for mode in ("script", "dsh"):
            cfg = plans.site_config(dict(self.site, mode=mode))
            self.assertEqual(cfg["mode"], mode)
            self.assertEqual(cfg["cases"], self.cfg["cases"])
            for name, expected in zip(IDS, ("block", "native_layers", "ranges", "direct_prefetch")):
                profile = cfg["cases"][name]["profile"]
                self.assertEqual(connector_adapters.contract(profile).collector, expected)
                self.assertEqual(profile["tensor_parallel_size"], 4 if name == "TC-03" else 8)
                self.assertEqual(profile["backend"], "FAKE")
                for key in ("workflow", "layerwise", "connector", "acceptance", "prompt", "model"):
                    self.assertEqual(profile[key], default["cases"][name]["profile"][key])
        self.assertEqual(self.cfg["cases"]["TC-03"]["profile"]["max_model_len"], 16384)
        with self.assertRaisesRegex(ValueError, "profile_set"):
            plans.site_config(dict(self.site, environment="a5"))

    def test_engine_specific_paths_and_independent_image_pins(self):
        site = dict(self.site, models={"DeepSeek-V4.1-Flash": "/data/vllm"})
        self.assertNotEqual(plans.site_config(site)["cases"]["TC-04"]["model"], "/data/vllm")
        site["checkpoints"] = {"deepseek-v41-sglang-w4a8": "/data/sglang"}
        site["images"] = {self.cfg["cases"][k]["image"]: "sha256:" + "b" * 64 for k in IDS[:-1]}
        cfg = plans.site_config(site)
        self.assertEqual(cfg["cases"]["TC-01"]["model"], "/data/vllm")
        self.assertEqual(cfg["cases"]["TC-04"]["model"], "/data/sglang")
        for name in IDS[:-1]:
            assembly.expand_case(cfg, name)
        with self.assertRaisesRegex(ValueError, "images.sglang-mooncake-w4a8"):
            assembly.expand_case(cfg, "TC-04")

    def test_trial_identity_does_not_depend_on_sharing_or_the_wrapper(self):
        opts = nightly.site_options(run_options.Selection(), SITE, SITE.read_bytes(), {})
        self.assertTrue(opts.trial)
        self.assertFalse(opts.shared)
        self.assertEqual(nightly.workspace.trigger(False, opts, {}), "trial")
        self.assertTrue(plans.profile_set({"profile_set": self.site["profile_set"]})["trial_only"])
        with self.assertRaisesRegex(ValueError, "正式站点"):
            tc02_site.new_site(SITE)
        default = ROOT / "config/a2-site.json"
        self.assertFalse(nightly.site_options(run_options.Selection(), default, default.read_bytes(), {}).trial)
        cfg = inspect_models.configuration("a2", SITE, enabled=True)
        self.assertEqual(cfg["enabled_cases"], IDS)
        with patch.object(preflight, "check_model"), \
                patch.object(inspect_models.manual_trial, "trial_checkpoint", return_value=ROOT) as discover, \
                patch.object(inspect_models, "inspect_folder", return_value=(1, 8)):
            self.assertEqual(inspect_models.inspect(cfg, enabled=True), 0)
            discover.assert_not_called()
            self.assertEqual(inspect_models.inspect(cfg), 2)
            discover.assert_called()

    def test_enabled_probe_requires_the_exact_batch_mount(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("TC-03", "TC-04"):
                with self.subTest(name=name):
                    cfg = deepcopy(self.cfg)
                    cfg["enabled_cases"] = [name]
                    row = cfg["cases"][name]
                    root = Path(tmp) / name
                    nested = root / "vendor" / "revision-1"
                    nested.mkdir(parents=True)
                    checkpoint(nested, row["profile"])
                    row.update(model=str(root), model_source="model_root/" + name)
                    self.assertEqual(inspect_models.manual_trial.trial_checkpoint(
                        {**cfg["defaults"], **row}, None), nested.resolve())
                    self.assertEqual(inspect_models.inspect(cfg, enabled=True), 2)
                    row.update(model=str(nested), model_source="site.models.example")
                    self.assertEqual(inspect_models.inspect(cfg, enabled=True), 0)

    def test_trial_rejected_before_clock_check_and_timer_enrollment(self):
        with self.assertRaisesRegex(ValueError, "正式站点"):
            tc02_site.verify_install_pins({}, self.cfg)
        with tempfile.TemporaryDirectory() as site:
            save(Path(site) / "nightly.json", self.site)
            with patch.dict(os.environ, UCM_DAILY_WHEEL_CHANNEL="nightly"), \
                    patch.object(nightly_timer.site_layout, "site_dir", return_value=Path(site)), \
                    patch.object(tc02_site, "verify"), patch.object(nightly_timer, "check_budget") as budget, \
                    patch.object(nightly_timer, "clock_check") as clock, patch.object(nightly_timer, "configure") as configure:
                for command in ("check-nightly", "enable-nightly"):
                    with self.subTest(command=command), self.assertRaisesRegex(ValueError, "正式定时"):
                        nightly_timer.main([command])
                budget.assert_not_called()
                clock.assert_not_called()
                configure.assert_not_called()

    def test_profiles_cannot_downgrade_the_selected_weight_or_cache_contract(self):
        original = plans.read

        def wrong_profile(data):
            data.clear()
            data.update(original(ROOT / "environments/profiles/a2/profile.minimax-w8a8-tp8.yaml"))

        def read(path, *args):
            data = original(path, *args)
            if path.name == filename:
                mutate(data)
            return data
        for name, mutate in (
                ("TC-01", lambda data: data.pop("image")),
                ("TC-03", lambda data: data.pop("image")),
                ("TC-04", lambda data: data.pop("image")),
                ("TC-01", lambda data: data.pop("min_shm_gib")),
                ("TC-01", lambda data: data.pop("min_host_available_gib")),
                ("TC-01", lambda data: data["engine_options"].pop("engram_config")),
                ("TC-01", wrong_profile),
                ("TC-03", lambda data: data.update(weight_format="w8a8_mxfp8")),
                ("TC-03", lambda data: data.update(transfer_mode="bulk")),
                ("TC-03", lambda data: data["engine_options"].update(prefix_caching=False)),
                ("TC-03", lambda data: data["engine_options"].update(mamba_cache_mode="none")),
                ("TC-04", lambda data: data["checkpoint"].pop("id")),
                ("TC-04", lambda data: data.pop("transfer_mode"))):
            filename = Path(self.cfg["cases"][name]["resource_profile_source"]).name
            with self.subTest(name=name, change=mutate), patch.object(plans, "read", side_effect=read):
                cfg = plans.site_config(self.site)
                self.assertEqual(set(IDS) & cfg["errors"].keys(), {name})

    def test_missing_or_ambiguous_profile_blocks_its_consumer_only(self):
        original = plans.read
        def read(path, *args):
            data = original(path, *args)
            if path == ROOT / "environments/a2.yaml":
                rules = data["profile_sets"]["modelslim-w4a8-daily"]["bindings"]["DeepSeek-V4.1-Flash"]
                if fault == "duplicate":
                    rules.append(deepcopy(rules[-1]))
                elif fault == "missing":
                    rules.pop()
                elif fault == "file":
                    del data["profiles"][rules[-1]["profile"]]
                elif fault == "connector":
                    rules[-1]["connector"] = "ucm"
                elif fault == "evidence":
                    rules[-1]["evidence_path"] = "hicache"
                elif fault == "engine":
                    rules[-1]["engine"] = "misspelled"
            return data
        for fault in ("duplicate", "missing", "file", "connector", "engine", "evidence"):
            with self.subTest(fault=fault), patch.object(plans, "read", side_effect=read):
                cfg = plans.site_config(self.site)
                self.assertEqual(set(IDS) & cfg["errors"].keys(), {"TC-04"})
                for name in IDS[:-1]:
                    self.assertEqual(cfg["cases"][name], self.cfg["cases"][name])

    def test_first_start_and_restart_use_the_same_implementation(self):
        with tempfile.TemporaryDirectory() as scratch:
            run = Path(scratch)
            output = run / "output"
            output.mkdir()
            for name in IDS:
                case = dict(self.cfg["cases"][name]["profile"], model_path="/models/daily")
                for phase in ("write-engine", "readback-engine"):
                    config = output / (phase + "-ucm.yaml" if "kv_ns_ids" in case else "ucm.yaml")
                    launch = engine_adapters.ENGINES[case["engine"]].command
                    args = launch(case, output, [], fake_store.transfer_config(config), {})
                    save(output / (phase + "-argv.json"), args)
                case_evidence.verify_engine_args(run, case)
                if case["engine"] == "vllm_ascend":
                    prefix = "--enable-prefix-caching"
                    self.assertEqual(args.count(prefix), 1)
                    for phase in ("write-engine", "readback-engine"):
                        path = output / (phase + "-argv.json")
                        original = json.loads(path.read_bytes())  # transfer config is phase-specific
                        for extra in ([], ["--no-enable-prefix-caching"], ["--no_enable_prefix_caching"],
                                      ["--enable-prefix-caching=false"], [prefix], [prefix, "false"]):
                            bad = original + extra if extra else [arg for arg in original if arg != prefix]
                            save(path, bad)
                            with self.subTest(name=name, phase=phase, extra=extra):
                                with self.assertRaisesRegex(ValueError, phase + " .*参数"):
                                    case_evidence.verify_engine_args(run, case)
                        save(path, original)
                if name == "TC-01":
                    for extra in (["--engram_config", '{"cpu_offload":false}'],
                                  ["--engram-config.cpu_offload", "false"],
                                  ["--engram_config.cpu_offload=false"], ["--block_size=32"]):
                        save(output / "readback-engine-argv.json", args + extra)
                        with self.assertRaisesRegex(ValueError, "参数冲突"):
                            case_evidence.verify_engine_args(run, case)
                if name == "TC-04":
                    for extra in (["--page_size", "16"], ["--page-size=16"]):
                        save(output / "readback-engine-argv.json", args + extra)
                        with self.assertRaisesRegex(ValueError, "参数冲突"):
                            case_evidence.verify_engine_args(run, case)
                if name == "TC-03":
                    self.assertIn("--enable-prefix-caching", args)
                    self.assertIn("--enable-chunked-prefill", args)
                    self.assertEqual(args[args.index("--mamba-cache-mode") + 1], "align")
                    for extra in ("--no_enable_prefix_caching", "--mamba-cache-mode=none",
                                  "--no-enable-chunked-prefill"):
                        save(output / "readback-engine-argv.json", args + [extra])
                        with self.assertRaises(ValueError):
                            case_evidence.verify_engine_args(run, case)
                context = engine_adapters.ENGINES[case["engine"]].context_flag
                short = args.copy()
                short[short.index(context) + 1] = "2048"
                for bad in (short, args + [context + "=2048"], args + ["--quantization", "fp8"]):
                    save(output / "readback-engine-argv.json", bad)
                    with self.assertRaises(ValueError):
                        case_evidence.verify_engine_args(run, case)
                if checkpoints.indexed(case):
                    bad = ["/models/other" if arg == "/models/daily" else arg for arg in args]
                    save(output / "readback-engine-argv.json", bad)
                    with self.assertRaisesRegex(ValueError, "模型挂载"):
                        case_evidence.verify_engine_args(run, case)
                flag = engine_adapters.ENGINES[case["engine"]].tp_flag
                args[args.index(flag) + 1] = str(case["tensor_parallel_size"] // 2)
                save(output / "readback-engine-argv.json", args)
                with self.assertRaises(ValueError):
                    case_evidence.verify_engine_args(run, case)
                if name == "TC-04":
                    self.assertIn("--enable-unified-cache-external-linker", args)
                    self.assertNotIn("--quantization", args)

    def test_resource_floors_only_affect_the_offload_consumer(self):
        site = deepcopy(self.site)
        site["resources"].update(shm_size="32767m")
        self.assertEqual(set(IDS) & plans.site_config(site)["errors"].keys(), {"TC-01"})
        site["resources"].update(shm_size="32768m", min_host_available_gib=1)
        cfg = plans.site_config(site)
        self.assertEqual(cfg["cases"]["TC-01"]["min_host_available_gib"], 192)
        self.assertNotIn("min_host_available_gib", self.cfg["cases"]["TC-03"])

    def test_host_memory_is_a_hardware_check_not_a_device_or_disk_estimate(self):
        row = {**self.cfg["defaults"], **self.cfg["cases"]["TC-01"]}
        with patch.object(preflight, "check_space"), patch.object(Path, "is_char_device", return_value=True), \
                patch.object(preflight, "mount_dir", return_value=ROOT), patch.object(preflight, "socket"), \
                patch.object(preflight.subprocess, "check_output"), patch.object(preflight, "device_snapshot", return_value={}):
            with patch.object(Path, "read_text", return_value="MemAvailable: 201326592 kB\n"):
                self.assertEqual(preflight.hardware(row, ROOT)["hostAvailableBytes"], 192 * 2**30)
            for info in ("MemAvailable: 201326591 kB", "MemTotal: 300000000 kB"):
                with patch.object(Path, "read_text", return_value=info), self.assertRaises(preflight.Problems):
                    preflight.hardware(row, ROOT)
            with patch.object(preflight, "available_host_bytes", side_effect=AssertionError):
                preflight.hardware({**self.cfg["defaults"], **self.cfg["cases"]["TC-02"]}, ROOT)


class MixedWeights(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = plans.site_config(plans.read(SITE))

    def prepare(self, name):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.row = dict(self.cfg["cases"][name], model=str(self.root), master_policy="managed")
        self.profile = self.row["profile"]
        checkpoint(self.root, self.profile)

    def change(self, name, mutate):
        data = json.loads((self.root / name).read_bytes())
        mutate(data)
        save(self.root / name, data)

    def resolve(self):
        return case_config.resolve(self.profile["id"], str(self.root), self.row["devices"], profile=self.profile)

    def test_host_mount_and_archived_evidence_agree(self):
        for name in ("TC-01", "TC-03", "TC-04"):
            self.prepare(name)
            row = {**self.cfg["defaults"], **self.row}
            with patch.object(preflight, "mount_dir", return_value=self.root), \
                    patch.object(preflight, "hardware", return_value={}):
                evidence = preflight.inspect(row, name, {}, self.root, Mock())
            actual = self.resolve()
            self.assertEqual(evidence["weightBytes"], actual["indexed_weight_bytes"])
            checkpoints.verify(self.profile, actual)
            checkpoints.verify_host(self.profile, actual, evidence)
            with self.assertRaises(ValueError):
                checkpoints.verify_host(self.profile, actual, dict(evidence, weightBytes=1))
            with self.assertRaises(ValueError):
                checkpoints.verify_host(self.profile, dict(actual, indexed_weight_bytes=None), evidence)
            for key in ("weightIndexSha256", "weightHeadersSha256", "quantizationDescriptionSha256"):
                with self.assertRaises(ValueError):
                    checkpoints.verify_host(self.profile, actual, dict(evidence, **{key: "a" * 64}))
            for key in ("weight_index_sha256", "weight_headers_sha256", "quantization_description_sha256"):
                with self.assertRaises(ValueError):
                    checkpoints.verify(self.profile, dict(actual, **{key: ""}))
            with (self.root / INDEX).open("a") as stream:
                stream.write("\n")
            with self.assertRaises(ValueError):
                checkpoints.verify_host(self.profile, self.resolve(), evidence)

    def test_redundant_shards_are_verified_by_content_and_bound_to_host_evidence(self):
        self.prepare("TC-01")
        mapping = json.loads((self.root / INDEX).read_bytes())["weight_map"]
        key = next(iter(mapping))
        original = self.resolve()
        # Add the same tensor to a different shard, after two unrelated entries.
        prefix = "layers.1.engram.embed."
        aux = {"%sweight" % prefix: ("I8", [3, 32]), "%sscale" % prefix: ("F8_E8M0", [3, 1]),
               key: ("I8", [1, 1])}
        path = self.root / "engram.safetensors"
        shard(path, aux)
        resolved = self.resolve()
        self.assertEqual(resolved["logical_weight_bytes"], original["logical_weight_bytes"])
        self.assertGreater(resolved["indexed_weight_bytes"], original["indexed_weight_bytes"])
        self.assertEqual(resolved["weight_replicas"], [
            dict(tensor=key, source=SHARD, copy=path.name, bytes=1, sha256=hashlib.sha256(b"\0").hexdigest())])
        evidence = dict(checkpoints.host_evidence(self.profile, resolved),
                        weightBytes=resolved["indexed_weight_bytes"], modelConfigSha256=resolved["model_config_sha256"])
        self.assertEqual((evidence["weightReplicaCount"], evidence["weightReplicaBytes"]), (1, 1))
        checkpoints.verify_host(self.profile, resolved, evidence)
        for field in ("weightReplicaCount", "weightReplicaBytes", "weightReplicasSha256", "logicalWeightBytes"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                checkpoints.verify_host(self.profile, resolved, {k: v for k, v in evidence.items() if k != field})
        resolved["weight_replicas"][0]["sha256"] = "a" * 64
        with self.assertRaises(ValueError):
            checkpoints.verify_host(self.profile, resolved, evidence)
        with path.open("r+b") as stream:
            stream.seek(-1, 2)
            stream.write(b"x")
        with self.assertRaisesRegex(ValueError, "冗余张量数据"):
            self.resolve()

    def test_quantization_and_expert_layers_are_not_inferred_from_directory_or_summary(self):
        for name, mutate in (
            (DESC, lambda data: data.pop("model.language_model.layers.44.mlp.experts.0.gate_proj.weight")),
            (DESC, lambda data: data.update({"model.language_model.layers.44.mlp.experts.0.up_proj.weight": "FLOAT"})),
            (DESC, lambda data: data.update(model_quant_type="W8A8_MXFP8")),
            ("config.json", lambda data: data["text_config"].update(num_hidden_layers=46)),
            ("config.json", lambda data: data["text_config"].update(quantization_config={"quant_method": "fp8"})),
            (INDEX, lambda data: data["weight_map"].pop("rot.weight")),
        ):
            with self.subTest(filename=name, mutate=mutate):
                self.prepare("TC-03")
                self.change(name, mutate)
                with self.assertRaises(ValueError):
                    self.resolve()

    def test_declared_rotation_must_match_the_model(self):
        self.prepare("TC-03")
        rotation = self.root / "optional/quarot.safetensors"
        shard(rotation, {"global_rotation": ("F32", [1, 1])})
        with self.assertRaisesRegex(ValueError, "QuaRot"):
            self.resolve()
        rotation.unlink()
        with self.assertRaisesRegex(ValueError, "QuaRot"):
            self.resolve()

    def test_index_header_and_file_must_match(self):
        for mode in ("lost", "truncated", "path", "gap", "swap", "duplicate"):
            self.prepare("TC-03")
            path = self.root / SHARD
            index = json.loads((self.root / INDEX).read_bytes())
            mapping = index["weight_map"]
            key = next(iter(mapping))
            if mode == "lost":
                path.unlink()
            elif mode == "truncated":
                path.write_bytes(path.read_bytes()[:-1])
            elif mode == "path":
                mapping[key] = "../external.safetensors"
            elif mode == "gap":
                mapping[key] = "quant_model_weights-00002-of-00003.safetensors"
            elif mode == "swap":
                mapping[key], mapping["rot.weight"] = mapping["rot.weight"], mapping[key]
            save(self.root / INDEX, index)
            if mode == "duplicate":
                raw = (self.root / INDEX).read_text()
                (self.root / INDEX).write_text('{"weight_map":{},' + raw[1:])
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                self.resolve()

    def test_engram_scale_shape_type_and_index_are_checked(self):
        prefix = "layers.1.engram.embed."
        for name, mutate in (
            (DESC, lambda data: data["optional"].pop("embedding_storage")),
            (DESC, lambda data: data["optional"]["embedding_storage"].update(version=2.0)),
            (DESC, lambda data: data["optional"]["embedding_storage"]["modules"][prefix[:-1]].update(axis=True)),
            (DESC, lambda data: data["optional"]["embedding_storage"]["modules"][prefix[:-1]].update(scale_shape=[3, True])),
            (DESC, lambda data: data.update(is_rot_used=0)),
            (DESC, lambda data: data.update({prefix + "quant_type": "FLOAT"})),
            (DESC, lambda data: data.update({"layers.0.ffn.experts.0.w1.weight": "INT8_SYM"})),
            (INDEX, lambda data: data["weight_map"].pop(prefix + "scale")),
            ("config.json", lambda data: data["text_config"].update(engram_num_embeddings=[4])),
        ):
            self.prepare("TC-01")
            self.change(name, mutate)
            with self.subTest(filename=name, mutate=mutate), self.assertRaises(ValueError):
                self.resolve()
        self.prepare("TC-04")
        for dtype, shape in (("I8", [3, 1]), ("F8_E8M0", [1, 3])):
            shard(self.root / "engram.safetensors", {prefix + "weight": ("I8", [3, 32]),
                                                   prefix + "scale": (dtype, shape)})
            with self.assertRaisesRegex(ValueError, "embed.scale"):
                self.resolve()

    def test_main_tensor_header_requires_storage_type_shape_and_correct_size(self):
        self.prepare("TC-03")
        path = self.root / SHARD
        raw = path.read_bytes()
        end = 8 + int.from_bytes(raw[:8], "little")
        key = "model.language_model.layers.44.mlp.experts.0.down_proj.weight"
        for fields in ({"dtype": "F64", "shape": [128, 128]}, {"dtype": "F8_E4M3"},
                       {"shape": [1, True]}, {"shape": [2, 1]}, {"dtype": None}):
            header = json.loads(raw[8:end])
            header[key].update(fields)
            if fields.get("dtype", "") is None:
                header[key].pop("dtype")
            changed = json.dumps(header).encode()
            path.write_bytes(len(changed).to_bytes(8, "little") + changed + raw[end:])
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.resolve()

    def test_container_measures_its_own_shm_and_review_requires_both_host_limits(self):
        self.prepare("TC-01")
        plan, output = self.root / "plan.json", self.root / "case.json"
        save(plan, self.profile)
        args = ["TC-01", str(self.root), self.row["devices"], str(output)]
        torch = Mock()
        torch.npu.device_count.return_value = 8
        with patch.dict(os.environ, {"UCM_CASE_PLAN": str(plan)}, clear=True), \
                patch.dict(sys.modules, {"torch": torch, "torch_npu": Mock()}), \
                patch.object(case_config.shutil, "disk_usage") as usage:
            usage.return_value.total = 32 * 2**30 - 1
            with self.assertRaisesRegex(ValueError, "/dev/shm"):
                case_config.main(args)
            torch.npu.device_count.assert_not_called()
            usage.return_value.total += 1
            case_config.main(args)
        actual = json.loads(output.read_bytes())
        evidence = {"hostAvailableBytes": 192 * 2**30}
        npu_policy.verify_host_limits(self.profile, actual, evidence)
        with self.assertRaisesRegex(ValueError, "MemAvailable"):
            npu_policy.verify_host_limits(self.profile, actual, {})
        with self.assertRaisesRegex(ValueError, "/dev/shm"):
            npu_policy.verify_host_limits(self.profile, dict(actual, shm_capacity_bytes=1), evidence)


class Replicas(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.mapping = {"x": "main.safetensors", "y": "a.safetensors", "z": "b.safetensors"}
        self.value = ("I8", [1, 2])
        for key, name in self.mapping.items():
            shard(self.root / name, {key: self.value, "x": self.value})

    def verify(self):
        return safetensor_files.verify_index(self.root, self.mapping, {}, {}, allow_replicas=True)

    def test_strict_default_and_multiple_replicas(self):
        with self.assertRaises(ValueError):
            safetensor_files.verify_index(self.root, self.mapping, {}, {})
        _, _, logical, copies = self.verify()
        self.assertEqual(logical, 6)
        self.assertEqual([(v["source"], v["copy"]) for v in copies],
                         [("main.safetensors", "a.safetensors"), ("main.safetensors", "b.safetensors")])
        with (self.root / "b.safetensors").open("r+b") as stream:
            stream.seek(-1, 2)
            stream.write(b"x")
        with self.assertRaisesRegex(ValueError, "冗余张量数据"):
            self.verify()

    def test_missing_canonical_unknown_tensor_and_mismatched_layout_are_rejected(self):
        for extra in ({"undeclared": self.value}, {"x": ("U8", [1, 2])},
                      {"x": ("I8", [2, 1])}, {"x": ("I8", [1, 1])}):
            shard(self.root / "a.safetensors", {"y": self.value, **extra})
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.verify()
        shard(self.root / "a.safetensors", {"y": self.value, "x": self.value})
        shard(self.root / "main.safetensors", {"y": self.value})
        with self.assertRaisesRegex(ValueError, "索引不一致"):
            self.verify()

    def test_short_reads_mid_check_changes_and_late_mismatch(self):
        for a, b, size in ((b"", b"", 1), (b"x", b"", 1),
                           (bytes(1048577), bytes(1048576) + b"x", 1048577)):
            with self.assertRaises(ValueError):
                safetensor_files.compare_ranges(io.BytesIO(a), io.BytesIO(b), size)
        with patch.object(safetensor_files, "file_identity", side_effect=[1, 2, 3, 4]):
            with self.assertRaisesRegex(ValueError, "校验期间"):
                self.verify()
