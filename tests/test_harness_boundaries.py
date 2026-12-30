"""Exercise the same production contracts from disposable suite and site copies."""
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import nightly
import case_evidence
import matrix
import plans
import run_options
import engine_adapters
import fake_store


class SuiteCopy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "cases"
        shutil.copytree(plans.CASES, self.root)
        self.suite = self.root / "kvclient"
        self.cfg = dict(version=2, test_root=str(self.root), mode="script")
        self.path = self.tmp / "site.json"

    def change(self, path, **items):
        path = self.suite / path
        path.write_text(json.dumps({**plans.read(path), **items}))

    def plan(self, **selection):
        self.path.write_text(json.dumps(self.cfg))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            status = nightly.preview(self.path, options=run_options.Selection(**selection))
        return status, json.loads(output.getvalue())

    def test_new_case_reuses_sglang_mooncake_without_a_new_binding_or_workflow(self):
        shutil.copytree(self.suite / "TC-04", self.suite / "TC-90")
        self.change("TC-90/case.yaml", id="TC-90")
        site = plans.read(plans.ROOT / "config/sites/a5-daily.json")
        site.update(test_root=str(self.root), enabled_cases=["TC-90"])
        for mode in ("script", "dsh"):
            cfg = plans.site_config(dict(site, mode=mode))
            self.assertEqual(cfg["errors"], {})
            self.assertEqual(cfg["enabled_cases"], ["TC-90"])
            row = cfg["cases"]["TC-90"]
            original = cfg["cases"]["TC-04"]
            for field in ("image", "model", "launch_env", "devices"):
                self.assertEqual(row[field], original[field])
            for field in ("workflow", "engine_options", "acceptance", "transfer_mode", "checkpoint"):
                self.assertEqual(row["profile"][field], original["profile"][field])
            self.assertEqual(row["profile"]["id"], "TC-90")
            self.assertEqual(row["profile"]["transfer_mode"], "direct_prefetch")
            self.assertEqual(row["image"], "sglang-mooncake")
        legacy = plans.site_config(dict(self.cfg, environment="a2"))["cases"]["TC-04"]
        self.assertEqual(legacy["profile"]["max_model_len"], 4096)
        self.assertNotIn("weight_format", legacy["profile"])
        self.assertNotIn("DEEPEP_HCCL_BUFFSIZE", legacy.get("launch_env", {}))

    def test_strict_profile_binding_is_local_and_default_variant_keeps_the_mapping(self):
        self.cfg.update(plans.read(ROOT / "config/sites/a5-daily.json"))
        self.change("TC-03/case.yaml", tensor_parallel_size=8, variant="default")
        status, plan = self.plan()
        self.assertEqual(status, 0)
        row = plan["cases"]["TC-03"]
        self.assertEqual(row["evidenceCollector"], "ranges")
        self.assertEqual(row["weightFormat"], "w8a8_mxfp8")
        self.assertEqual(row["resourceProfile"], "environments/profiles/a5/profile.glm-flash-mooncake.yaml")
        self.assertEqual(row["imageId"], self.cfg["images"]["vllm"])
        read = plans.read

        def broken(path, *args, **kw):
            data = read(path, *args, **kw)
            if path == ROOT / "environments/a5.yaml":
                if fault == "missing":
                    del data["profiles"]["glm-flash-mooncake"]
                elif fault == "null":
                    data["profiles"]["glm-flash-mooncake"] = None
            if path == ROOT / "environments/bindings.yaml":
                variants = data["vllm_ascend"]["variants"]
                entry = next(x for x in variants if x["model"] == "GLM-5.3-Flash")
                if fault == "ambiguous":
                    variants.append(dict(entry, variant="default", tensor_parallel_size=8))
                elif fault == "incomplete":
                    del entry["profile"]
                elif fault == "unknown-field":
                    entry["profiel"] = "typo"
                elif fault == "invalid-connector":
                    entry["connector"] = "mooncak"
                elif fault == "invalid-tp":
                    entry.update(variant="default", tensor_parallel_size=8.0)
            return data

        for fault in ("missing", "null", "ambiguous", "incomplete", "unknown-field", "invalid-connector", "invalid-tp"):
            with self.subTest(fault=fault), patch.object(plans, "read", side_effect=broken):
                status, plan = self.plan()
                self.assertEqual(status, 2)
                self.assertEqual(set(plan["errors"]), {"TC-03"})
                self.assertEqual(plan["cases"]["TC-04"]["evidenceCollector"], "direct_prefetch")
                self.assertEqual(self.plan(cases=("TC-02",))[0], 0)

    def test_profile_may_fill_but_not_override_explicit_case_requirements(self):
        self.cfg.update(environment="a5", enabled_cases=["TC-03", "TC-04"])
        path = self.suite / "TC-03/case.yaml"
        original = plans.read(path)
        for field, bad in (("transfer_mode", "typo"), ("transfer_mode", None), ("tensor_parallel_size", 4),
                           ("npu_count", 4), ("quantization", "unknown"), ("reasoning_parser", "other"),
                           ("expert_parallel", False), ("expert_parallel", 1),
                           ("checkpoint", dict(original["checkpoint"], directory="other"))):
            with self.subTest(field=field, bad=bad):
                path.write_text(json.dumps({**original, field: bad}))
                status, plan = self.plan()
                self.assertEqual(status, 2)
                self.assertEqual(set(plan["errors"]), {"TC-03"})
                self.assertIn(field, plan["errors"]["TC-03"])
        path.write_text(json.dumps(dict(original, transfer_mode="layerwise_ranges", tensor_parallel_size=8,
                                        expert_parallel=True)))
        self.assertEqual(self.plan()[0], 0)

    def test_full_binding_cannot_drop_its_required_profile_and_silently_enable_ep(self):
        self.cfg.update(plans.read(ROOT / "config/sites/a5-daily.json"))
        read = plans.read

        def missing(path, *args, **kwargs):
            doc = read(path, *args, **kwargs)
            if path == ROOT / "environments/bindings.yaml":
                entry = next(x for x in doc["vllm_ascend"]["variants"] if x.get("image") == "minimax")
                del entry["profile"]
            return doc

        with patch.object(plans, "read", side_effect=missing):
            status, plan = self.plan()
        self.assertEqual(status, 2)
        self.assertEqual(set(plan["errors"]), {"TC-02"})
        self.assertIn("profile", plan["errors"]["TC-02"])

    def test_explicit_expert_parallel_checks_the_final_choice_after_environment_overrides(self):
        # MiniMax has a binding default of true and an A5-specific override of false.
        self.cfg.update(enabled_cases=["TC-02", "TC-03"])
        for env, required in (("a2", True), ("a5", False)):
            self.cfg["environment"] = env
            with self.subTest(env=env):
                self.change("TC-02/case.yaml", expert_parallel=required)
                status, plan = self.plan()
                self.assertEqual(status, 0)
                self.assertIs(plan["cases"]["TC-02"]["expertParallel"], required)
                self.change("TC-02/case.yaml", expert_parallel=not required)
                status, plan = self.plan()
                self.assertEqual(status, 2)
                self.assertEqual(set(plan["errors"]), {"TC-02"})
                self.assertIn("expert_parallel", plan["errors"]["TC-02"])

    def test_controller_switch_preserves_evidence_but_station_can_select_another_collector(self):
        self.cfg.update(enabled_cases=["TC-01", "TC-02", "TC-03", "TC-04"])
        for env in ("a2", "a3", "a5"):
            routes = ["ranges", "direct_prefetch"] if env == "a5" else ["layer", "hicache"]
            previews = []
            for mode in ("script", "dsh"):
                self.cfg.update(environment=env, mode=mode)
                status, plan = self.plan()
                self.assertEqual(status, 0)
                self.assertEqual([plan["cases"][key]["evidenceCollector"] for key in plan["enabledCases"]],
                                 ["block", "native_layers", *routes])
                previews.append(plan)
            for key in ("caseDefinitionsSha256", "deploymentSha256", "cases"):
                self.assertEqual(previews[0][key], previews[1][key])
            self.assertNotEqual(previews[0]["configurationSha256"], previews[1]["configurationSha256"])

    def test_new_case_inherits_engine_without_model_or_connector_binding(self):
        # Inject an engine default to check that the base is not copied into case definitions.
        read = plans.read

        def engine_default(path, *args, **kwargs):
            doc = read(path, *args, **kwargs)
            if path == plans.ROOT / "environments/a5.yaml":
                doc["engines"] = {"sglang": {
                    "launch_env": {"UCM_ASCEND_INIT": "image"},
                    "base_image": {"id": "sha256:" + "b" * 64,
                                   "source": "example.invalid/runtime@sha256:" + "c" * 64}}}
            return doc

        override = patch.object(plans, "read", side_effect=engine_default)
        override.start()
        self.addCleanup(override.stop)
        shutil.copytree(self.suite / "TC-04", self.suite / "TC-90")
        self.change("TC-90/case.yaml", id="TC-90", model="New-Model", tensor_parallel_size=8)
        self.cfg.update(environment="a5", enabled_cases=["TC-90"])
        for mode in ("script", "dsh"):
            cfg = plans.site_config(dict(self.cfg, mode=mode))
            self.assertEqual(cfg["errors"], {})
            self.assertEqual(cfg["enabled_cases"], ["TC-90"])
            row = cfg["cases"]["TC-90"]
            self.assertEqual(row["image"], "sglang")
            self.assertEqual(row["launch_env"], {"UCM_ASCEND_INIT": "image"})
            self.assertEqual(row["launch_env_source"], {"UCM_ASCEND_INIT": "engine"})
            for sibling in ("TC-04", "TC-05"):
                self.assertEqual(row["profile"]["base_image"], cfg["cases"][sibling]["profile"]["base_image"])
                self.assertIsNot(row["profile"]["base_image"], cfg["cases"][sibling]["profile"]["base_image"])
            self.assertNotIn("engine_options", row["profile"])
        self.cfg["resources"] = {"launch_env": {"UCM_ASCEND_INIT": "0"}}
        row = plans.site_config(self.cfg)["cases"]["TC-90"]
        self.assertEqual(row["launch_env_source"]["UCM_ASCEND_INIT"], "site")
        self.assertEqual(row["launch_env"]["UCM_ASCEND_INIT"], "0")

    def test_bad_engine_launch_setting_leaves_other_engines_runnable(self):
        read = plans.read
        def bad_setting(path, *args, **kwargs):
            doc = read(path, *args, **kwargs)
            if path == plans.ROOT / "environments/a5.yaml":
                doc["engines"] = {"sglang": {"launch_env": {"LD_PRELOAD": "unsafe"}}}
            return doc

        with patch.object(plans, "read", side_effect=bad_setting):
            cfg = plans.site_config(dict(self.cfg, environment="a5"))
        self.assertEqual(set(cfg["errors"]), {"TC-04", "TC-05"})
        self.assertEqual(set(cfg["cases"]), {"TC-01", "TC-02", "TC-03"})

    def test_ambient_environment_cannot_overrule_frozen_input(self):
        self.cfg["resources"] = {"launch_env": {"HCCL_BUFFSIZE": "768"}}
        for expected in ("768", "512"):
            cfg = plans.site_config(self.cfg)
            code, plan = self.plan()
            self.assertEqual(code, 0)
            case = plan["cases"]["TC-02"]
            self.assertEqual(case["launchEnv"]["HCCL_BUFFSIZE"], expected)
            child = {}
            ambient = dict(HCCL_BUFFSIZE="1024", UCM_DAILY_WHEEL_BASE="test", UCM_DSH_API_KEY="never")
            def run(name, cmd, env):
                child.update(env)
                return 0
            row = nightly.expand_case(cfg, "TC-02", diagnose=True)
            matrix.submit({"TC-02":row}, ambient, run, mode="script")
            self.assertEqual(child["HCCL_BUFFSIZE"], expected)
            self.assertNotIn("UCM_DSH_API_KEY", child)
            self.assertIn("HCCL_BUFFSIZE", case["launchEnvSource"])
            self.assertEqual(ambient["HCCL_BUFFSIZE"], "1024")
            self.cfg.pop("resources", None)
        with self.assertRaises(ValueError):
            plans.site_config(dict(self.cfg, resources={"launch_env": {"PYTHONPATH": "bad"}}))

    def test_offline_plan_marks_bad_rc_configuration_separately(self):
        with patch.object(plans, "POLICY", self.tmp / "no-release.yaml"):
            code, plan = self.plan()
            self.assertEqual(code, 0)
            self.assertIn("TC-02", plan["cases"])
            self.assertIn("no-release.yaml", plan["releasePolicyError"])
            self.assertIsNone(plan["missingReleaseCases"])

    def test_strategy_is_a_site_decision(self):
        self.change("suite.yaml", mode="dsh")
        with self.assertRaisesRegex(ValueError, "mode"):
            self.plan()

    def test_preview_separates_draft_errors_from_selected_and_full_validation(self):
        self.change("TC-03/case.yaml", unexpected="bad")
        for selection in ({}, {"cases":("TC-02",)}):
            status, plan = self.plan(**selection)
            self.assertEqual(status, 0)
            self.assertEqual(list(plan["inactiveErrors"]), ["TC-03"])
            self.assertFalse(plan["errors"])
        status, plan = self.plan(all_cases=True)
        self.assertEqual(status, 2)
        self.assertIn("TC-03", plan["errors"])
        self.assertEqual(plan["scheduledCases"], ["TC-02"])

    def test_missing_file_keeps_failed_group_in_result_and_other_group_executable(self):
        self.change("suite.yaml", enabled_cases=["TC-02", "TC-03"])
        (self.suite / "TC-03/case.yaml").unlink()
        status, plan = self.plan()
        self.assertEqual(status, 2)
        self.assertIn("case.yaml", plan["errors"]["TC-03"])
        self.assertIn("TC-02", plan["cases"])
        self.assertEqual(self.plan(cases=("TC-02",))[0], 0)
        self.assertEqual(plan["enabledCases"], ["TC-02", "TC-03"])

    def test_one_tool_lock_drives_bundling_image_and_dependency_probe(self):
        import images
        import toolchain

        data = plans.read(toolchain.LOCK)
        pins = toolchain.read()
        for name, item in data.items():
            self.assertIn(item["version"], pins[name + "_file"])
            self.assertEqual(toolchain.packages(pins)[pins[name + "_file"]], item["sha256"])
        with patch.object(images.subprocess, "run") as run:
            images.dependencies("test-image", plans.definition("TC-02"), None)
        command = run.call_args.args[0]
        self.assertIn(f'daily_tool_pins="{toolchain.versions()}"', command[command.index("-euc")+1])
        self.assertNotIn("-v", command)
        for bad in (dict(data, extra={}), dict(data, dsh=dict(data["dsh"], version="x;exit")),
                    dict(data, node=dict(data["node"], sha256="0")),
                    dict(data, wrapt=dict(data["wrapt"], download_path="../outside"))):
            self.path.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                toolchain.read(self.path)
        self.path.write_text('{"node": {}, "node": {}}')
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            toolchain.read(self.path)

    def test_base_image_inspection_never_passes_npus_mounts_or_host_configuration(self):
        import images
        import tc02_site

        base = tc02_site.BaseImage()
        image = "sha256:" + "7"*64
        profile = plans.definition("TC-02")
        with (patch.object(images.subprocess, "check_output", return_value=image+" linux/arm64"),
              patch.object(images.subprocess, "run") as run):
            base.prepare("local:engine", None, profile, None, local_only=True)
            run.assert_not_called()
            base.prepare("local:engine", None, profile, None)
            cmd = run.call_args.args[0]
            for arg in (image, "--read-only", "vllm", "vllm_ascend", "torch_npu", "none"):
                self.assertIn(arg, cmd)
            self.assertIn("CPython 3.12", "".join(cmd))
            for arg in ("--device", "--privileged", "-v", "UCM_PREPARED_TOOLS", "local:engine"):
                self.assertNotIn(arg, "".join(cmd))
            run.side_effect = subprocess.CalledProcessError(1, cmd)
            with self.assertRaisesRegex(ValueError, "Python 3.12"):
                base.prepare("local:engine", None, profile, None)

    def test_a5_uses_the_same_case_without_a2_hccl_or_mismatched_cards(self):
        import ascend_devices
        self.cfg["environment"] = "a5"
        code, plan = self.plan()
        self.assertEqual(code, 0)
        self.assertEqual(plan["environment"], "a5")
        self.assertEqual(plan["enabledCases"], ["TC-02"])
        slot = plan["cases"]["TC-02"]
        self.assertEqual(slot["model"], "/home/models/MiniMax-M2.7-w8a8-QuaRot")
        self.assertEqual(slot["devices"], "0,1,2,3,4,5,6,7")
        self.assertEqual(slot["variant"], "w8a8")
        self.assertEqual(slot["cardFamily"], "950")
        self.assertEqual(slot["launchEnv"], {})
        self.assertIsNone(slot["cardModel"])
        self.assertEqual(slot["engineMemoryArgs"], ["--gpu-memory-utilization","0.85"])
        row = nightly.expand_case(plans.site_config(self.cfg), "TC-02", diagnose=True)
        def info(model):
            return "\n".join(f"| {i} {model} | OK |\n| 0 0000:C1 | 0 0 / 0 3414 / 131072 |\n"
                             f"No running processes found in NPU {i}" for i in range(8))
        for model in ("950DT", "950PR", "Ascend950DT"):
            self.assertEqual(ascend_devices.device_snapshot(info(model), row)["cardModels"]["7"], model)
        for data in (info("910B3"), info("950PR").replace("0 950PR", "0 950DT", 1)):
            with self.assertRaisesRegex(ValueError, "950"):
                ascend_devices.device_snapshot(data, row)
        self.cfg["resources"] = {"card_family": "910"}
        with self.assertRaisesRegex(ValueError, "card_family"):
            self.plan()
        self.cfg.pop("resources")
        self.cfg.pop("environment")
        a2 = self.plan()[1]["cases"]["TC-02"]
        self.assertEqual(a2["cardModel"], "910B3")
        self.assertEqual(a2["steps"], slot["steps"])
        self.assertEqual(a2["checks"], slot["checks"])
        self.assertEqual(a2["launchEnv"]["HCCL_OP_EXPANSION_MODE"], "AIV")

    def test_multi_case_update_only_changes_the_requested_binding(self):
        import tc02_site

        self.change("suite.yaml", enabled_cases=["TC-02", "TC-03"])
        self.cfg.update(images={"minimax":"sha256:" + "b"*64},
                        models={"MiniMax-M2.7": "/old/mini", "GLM-5.3-Flash": "/old/flash"})
        self.path.write_text(json.dumps(self.cfg))
        before = self.path.read_bytes()
        proposed = self.tmp / "new.json"
        for wrong in (("/single",), ("TC-04=/inactive",), ("TC-02=rel",),
                      ("TC-02=/one","TC-02=/two"), ("TC-02=/x/../outside",)):
            with self.assertRaises(ValueError):
                tc02_site.check_upgrade(self.path, str(proposed), *wrong)
            self.assertFalse(proposed.exists())
        with patch.object(tc02_site.preflight, "check_model", side_effect=ValueError("missing shard")):
            with self.assertRaisesRegex(ValueError, "missing shard"):
                tc02_site.check_upgrade(self.path, str(proposed), "TC-02=/mnt/new")
        self.assertFalse(proposed.exists())
        with patch.object(tc02_site.preflight, "check_model",
                          return_value=({"model_variant":"w8a8","tensor_parallel_size":8}, 10)) as check:
            tc02_site.check_upgrade(self.path, str(proposed), "TC-02=/mnt/new")
            check.assert_called_once()
            self.assertEqual(check.call_args.args[0]["model"], "/mnt/new")
        self.assertEqual(self.path.read_bytes(), before)
        expected = dict(self.cfg, models={**self.cfg["models"], "MiniMax-M2.7":"/mnt/new"})
        self.assertEqual(plans.read(proposed), expected)

    def test_shared_model_binding_cannot_move_an_unselected_peer(self):
        import tc02_site

        self.change("suite.yaml", enabled_cases=["TC-01","TC-04"])
        self.path.write_text(json.dumps(self.cfg))
        proposed = self.tmp / "out.json"
        with self.assertRaisesRegex(ValueError, "TC-04"):
            tc02_site.check_upgrade(self.path, str(proposed), "TC-01=/move")
        self.assertFalse(proposed.exists())
        self.change("TC-01/case.yaml", checkpoint={"id":"va","directory":"va"})
        with patch.object(tc02_site.preflight, "check_model",
                          return_value=({"model_variant":"default","tensor_parallel_size":8}, 10)):
            tc02_site.check_upgrade(self.path, str(proposed), "TC-01=/move")
        self.assertEqual(plans.read(proposed), {**self.cfg,"checkpoints":{"va":"/move"}})

    def test_different_checkpoint_ids_take_precedence_over_model_fallback(self):
        self.cfg["models"] = {"DeepSeek-V4.1-Flash": "/legacy"}
        for name, label in (("TC-01","va4"), ("TC-04","sg4")):
            self.change(name+"/case.yaml", checkpoint={"id":label,"directory":label})
        self.cfg["checkpoints"] = {"va4": "/mnt/va", "sg4": "/data/sg"}
        status, plan = self.plan()
        self.assertEqual(status, 0)
        self.assertEqual([plan["cases"][n]["model"] for n in ("TC-01", "TC-04")],
                         ["/mnt/va", "/data/sg"])
        self.assertEqual(plan["cases"]["TC-01"]["modelSource"], "site.checkpoints.va4")
        self.cfg["checkpoints"].pop("sg4")
        self.assertEqual(self.plan()[1]["cases"]["TC-04"]["model"], "/data/models/sg4")
        self.change("TC-04/case.yaml", checkpoint={"id":"../escape","directory":"sg4"})
        self.assertIn("TC-04",self.plan(all_cases=True)[1]["errors"])

    def test_engine_rejects_unregistered_quantization_before_model_or_docker(self):
        self.change("TC-05/case.yaml", quantization="ascend", variant="w8a8", supported_variants=["w8a8"],
                    npu_count=8, tensor_parallel_size=8, checkpoint=dict(directory="demo",num_hidden_layers=78))
        status, plan = self.plan(cases=("TC-05",))
        self.assertEqual(status, 2)
        self.assertIn("sglang", plan["errors"]["TC-05"])

    def test_engine_specific_tp_evidence(self):
        out = self.tmp / "output"
        out.mkdir()
        for name, flag in (("TC-01","--tensor-parallel-size"),("TC-05","--tp-size")):
            plan = dict(plans.definition(name), tensor_parallel_size=8)
            launch = engine_adapters.ENGINES[plan["engine"]].command
            args = launch(dict(plan, model_path="/models/daily"), out, [],
                          fake_store.transfer_config(out / "ucm.yaml"), {})
            for stage in ("write", "readback"):
                (out / (stage + "-engine-argv.json")).write_text(json.dumps(args))
            case_evidence.verify_engine_args(self.tmp, plan)
            args[args.index(flag) + 1] = "4"
            (out / "readback-engine-argv.json").write_text(json.dumps(args))
            with self.assertRaisesRegex(ValueError,"并行"):
                case_evidence.verify_engine_args(self.tmp, plan)

    def test_ready_timeout_conflict_surfaces_in_plan(self):
        self.cfg["defaults"] = dict(ready_seconds=4200, timeout_seconds=9600)
        status, plan = self.plan()
        self.assertEqual(status,2)
        self.assertIn("ready_seconds",plan["errors"]["TC-02"])

    def test_missing_or_broken_repository_only_blocks_its_consumers(self):
        import artifact_sources
        from candidates import prepare
        import releases
        for kind, bad, inactive in (("mooncake", "TC-03", ["TC-03", "TC-04"]),
                                    ("wheel", "TC-02", ["TC-01", "TC-02", "TC-05"])):
            for value in (None, {"repository": "bad/repo"}):
                with self.subTest(kind=kind, value=value), patch.dict(artifact_sources.SOURCES, {kind: value}):
                    status, result = self.plan()
                    self.assertEqual(status, 0 if kind == "mooncake" else 2)
                    self.assertEqual(sorted({**result["errors"], **result["inactiveErrors"]}), inactive)
                    self.assertEqual(self.plan(cases=(bad,))[0], 2)
                    ok = "wheel" if kind == "mooncake" else "mooncake"
                    self.assertIn("github.com", releases.release_base(ok, "0.1.0rc10"))
                    with self.assertRaisesRegex(ValueError, kind):
                        releases.release_base(kind, "0.1.0rc10")
                    with self.assertRaisesRegex(ValueError, kind):
                        prepare(self.tmp, "plugin" if kind == "mooncake" else kind,
                                "0.1.0rc10", "a"*40, "b"*40)

    def test_partial_source_map_loads_in_fresh_cli_and_full_lint_still_fails(self):
        import artifact_sources
        sources = plans.read(artifact_sources.CONFIG)
        del sources["mooncake"]
        checkout = self.tmp / "checkout"
        for d in ("config", "environments", "tasks/daily", "scripts/daily", "testcases"):
            shutil.copytree(ROOT / d, checkout / d)
        path = checkout / "config/sources.json"
        path.write_text(json.dumps(sources))
        with self.assertRaises(ValueError):
            artifact_sources.load(path)
        cli = [sys.executable, "scripts/daily/nightly.py", "--plan"]
        result = subprocess.run(cli, cwd=checkout, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["enabledCases"], ["TC-02"])
        result = subprocess.run([*cli, "--all"], cwd=checkout, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(sorted(json.loads(result.stdout)["errors"]), ["TC-03", "TC-04"])

    def test_installer_and_engine_use_runtime_tree_without_examples(self):
        checkout = self.tmp / "checkout"
        for name in ("config", "tasks", "scripts", "testcases", "environments", "deploy"):
            shutil.copytree(ROOT / name, checkout / name)
        shutil.copyfile(ROOT / "daily.py", checkout / "daily.py")
        script = "import sys; sys.path.insert(0, 'scripts/daily'); import tc02_site; " \
                 "print(tc02_site.bootstrap_case(tc02_site.site_template())[0])"
        for command in ([sys.executable, "-c", script],
                        [sys.executable, "daily.py", "plan"]):
            result = subprocess.run(command, cwd=checkout, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("TC-02", result.stdout)
        # Cleanup must work even after a failed install with no venv or engine pid.
        result = subprocess.run(["bash", "tasks/daily/engine.sh", "cleanup"], cwd=checkout,
                                env={"RUN_OUTPUT": str(self.tmp / "job")}, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(plans.read(checkout / "config/single-image-site.json"), plans.read(ROOT / "examples/nightly.json"))

    def test_batch_lists_one_shared_wait_and_sequential_docker_limits(self):
        _, plan = self.plan()
        budget = plan["budget"]
        self.assertEqual(list(budget["caseDockerSeconds"]), ["TC-02"])
        self.assertEqual(budget["configuredSeconds"], 9000 + 600 + 3000)
        self.assertEqual(budget["serviceTemplateSeconds"], 20 * 3600)
        self.cfg["defaults"] = dict(step_seconds=5200, ready_seconds=4200, cleanup_seconds=900, timeout_seconds=9600)
        _, plan = self.plan(all_cases=True)
        self.assertEqual(plan["budget"]["configuredSeconds"], 5 * (9600 + 900) + 3000)

    def test_damaged_plugin_archive_does_not_block_wheel_staging(self):
        import candidate_inputs
        import tarfile

        kinds = {"wheel", "mooncake"}
        result = dict(source="a"*40, candidates={k: {} for k in kinds}, repositories={k: {"status": "ready"} for k in kinds})
        with patch("releases.stage", side_effect=[tarfile.ReadError("incomplete plugin"), None]) as stage:
            candidate_inputs.stage(result, kinds, self.tmp, "b"*40, {}, run_options.Selection(), "")
        self.assertEqual([call.args[0] for call in stage.call_args_list], ["mooncake", "wheel"])
        self.assertEqual(list(result["candidates"]), ["wheel"])
        self.assertEqual(result["repositories"]["mooncake"]["phase"], "download")
        self.assertEqual(result["repositories"]["wheel"]["download"], "verified")

    def simulate_cases(self, fail, invalidate_first=False):
        import batch_cases
        from types import SimpleNamespace

        names = ["TC-01", "TC-02"]
        cfg = plans.site_config(self.cfg)
        rows = {name: {"model": "/model", "devices": "0", "image": "image",
                       "profile": cfg["cases"][name]["profile"]} for name in names}
        resources = {name: {} for name in names}
        result = dict(artifacts=dict.fromkeys(names, "wheel"), enabledCases=names, mode="script",
                      instances={name: {"devices": row["devices"]} for name, row in rows.items()},
                      candidates={"wheel": {"lock": "pin", "base": "release", "source_sha": "c"*40}}, cases={})
        if invalidate_first:
            del rows["TC-01"]["model"]
        seen = []

        def execute(name, row, cmd, env, folder, entry, check, catalog):
            self.assertNotIn("UCM_DSH_API_KEY", env)
            self.assertNotIn("UCM_RC_TOKEN_FILE", env)
            self.assertNotIn("http_proxy", env)
            seen.append(name)
            if fail and name == names[0]:
                entry.update(status="failed", phase="write", error="answer mismatch")
                return 1
            entry.update(status="passed", phase="passed")
            return 0

        release = {"status": "observed", "containerRemoved": True}
        responses = [release] if invalidate_first else [OSError("device poll failed"), release]
        with patch("progress.identify", return_value=self.tmp/"run"), \
             patch("progress.object_at", return_value={}), \
             patch("preflight.release_state", side_effect=responses), \
             patch("ascend_devices.container_present", return_value=False) as recheck:
            code = batch_cases.run(self.tmp, result, rows, resources, None, False,
                                   SimpleNamespace(name=str(self.tmp)),
                                   {"UCM_DSH_API_KEY": "fixture", "UCM_RC_TOKEN_FILE": "/file", "http_proxy": "host"},
                                   execute, "script")
        if not invalidate_first:
            recheck.assert_called_once_with("run")
        self.assertEqual(seen, names[1:] if invalidate_first else names)
        self.assertEqual(result["cases"]["TC-02"]["status"], "passed")
        return code, result["cases"]["TC-01"]

    def test_missing_session_cannot_succeed(self):
        import batch_cases
        entry = {"status": "passed"}
        self.assertEqual(batch_cases.complete("TC-02", {}, entry, None, 0), 2)
        self.assertEqual(entry["phase"], "report-validation")

    def test_isolation_on_unexpected_plugin_errors(self):
        import candidate_inputs
        kinds = {"wheel", "mooncake"}
        result = dict(source="a"*40, candidates={k: {} for k in kinds},
                      repositories={k: {"status": "ready"} for k in kinds})
        with patch("releases.stage", side_effect=[AttributeError("private"), None]):
            candidate_inputs.stage(result, kinds, self.tmp, "b"*40, {}, run_options.Selection(), "")
        self.assertEqual(list(result["candidates"]), ["wheel"])
        self.assertEqual(result["repositories"]["mooncake"]["error"], "AttributeError")
        self.assertNotIn("private", str(result))

    def test_failed_business_assertion_survives_secondary_cleanup_failure(self):
        code, entry = self.simulate_cases(True)
        self.assertEqual((code, entry["phase"], entry["error"]), (1, "write", "answer mismatch"))
        self.assertEqual(entry["release"]["status"], "unknown")

    def test_resource_observer_error_allows_next_case_after_confirmed_removal(self):
        code, entry = self.simulate_cases(False)
        self.assertEqual((code, entry["phase"]), (2, "resource-release"))
        self.assertEqual(entry["workflowStatus"], "passed")

    def test_invalid_child_launch_parameters_only_reject_one_row(self):
        code, entry = self.simulate_cases(False, invalidate_first=True)
        self.assertEqual((code, entry["phase"]), (2, "configuration"))

    def test_container_selects_the_same_artifact_as_the_host_and_handler(self):
        import connector_adapters
        import dispatch
        import os

        for name, kind, slot in (("TC-02", "wheel", "wheel"), ("TC-03", "mooncake", "plugin")):
            case = plans.definition(name)
            self.path.write_text(json.dumps(case))
            command = [sys.executable, str(ROOT / "tasks/daily/case_config.py"), "--artifact", str(self.path)]
            output = subprocess.check_output(command, text=True, timeout=10).strip()
            release = connector_adapters.input_artifact(output)
            self.assertEqual(output, kind)
            self.assertIs(release, connector_adapters.input_artifact(case["connector"]))
            self.assertEqual(output, matrix.artifact(name, {"profile": case}))
            with patch.dict(os.environ, {"UCM_CASE_PLAN": str(self.path)}):
                profile = dispatch.load_profile(output)
                self.assertIn(slot, profile["tasks"]["download"]["outputs"])
                self.assertIn(slot, profile["tasks"]["install"]["inputs"])
                self.assertEqual(profile["tasks"]["install"]["handler"], release.installer)
                with self.assertRaisesRegex(ValueError, "Connector"):
                    dispatch.load_profile("wheel" if slot == "plugin" else "mooncake")

    def test_every_registered_case_has_an_evidence_collector_and_known_actions(self):
        import connector_adapters
        import criteria
        import dispatch
        import scenarios

        for name in plans.site_config(self.cfg)["catalog"]:
            profile = plans.definition(name)
            contract = connector_adapters.contract(profile)
            runtime = dispatch.load_profile(profile["connector"])
            steps = scenarios.action_names(profile)
            self.assertTrue(set(steps) <= set(runtime["tasks"]))
            self.assertEqual(len(scenarios.engine_logs(profile)), 1 + int("restart" in steps))
            for phase, counters in (("write", contract.write_metrics), ("readback", contract.read_metrics)):
                checks = criteria.required_checks(name, phase, profile)
                self.assertTrue({"answer_correct", "no_cache_errors"} <= checks)
                mapping = contract.metrics(phase)
                self.assertEqual(tuple(mapping.values()), counters)
                self.assertTrue(set(mapping) <= checks)
                self.assertFalse(set(counters) & checks)
                if contract.collector != "native_layers":
                    self.assertIn("connector_evidence", checks)
                if phase == "readback":
                    self.assertIn("written_objects_read", checks)

    def test_execution_and_deployment_are_independent_of_inactive_policy(self):
        first = plans.site_config(self.cfg)
        later = plans.site_config(dict(self.cfg, mooncake_sha="f"*40))
        friday, monday = plans.rules(), dict(plans.rules(), weekday=1)
        self.assertEqual(plans.configuration_digest(first, b"", friday),
                         plans.configuration_digest(later, b"", monday))
        original = plans.identities(first, b"")
        other_path = plans.site_config(dict(self.cfg, models={"MiniMax-M2.7": "/other"}))
        moved = plans.identities(other_path, b"")
        self.assertNotEqual(moved["deploymentSha256"], original["deploymentSha256"])
        self.assertEqual(moved["caseDefinitionsSha256"], original["caseDefinitionsSha256"])
        for cfg in (first, later):
            cfg["enabled_cases"] = ["TC-03"]
        self.assertNotEqual(plans.configuration_digest(first, b""), plans.configuration_digest(later, b""))

    def test_review_uses_archived_verdict_but_current_policy_is_required_to_promote(self):
        import execution_archive as archive
        import promotion
        import time

        cfg = plans.site_config(self.cfg)
        policy = plans.rules()
        report = dict(batch=self.tmp.name, started=time.time(), caseStatus="passed", mode="dsh",
                      releasePolicy=policy, releasePolicySha256=plans.digest(policy),
                      cases={}, enabledCases=policy["wheel_required"], phase="rc-gate",
                      **plans.identities(cfg, b""))
        self.assertTrue(archive.record(self.tmp, report, nightly.save))
        with patch.object(plans, "rules", return_value=dict(policy, weekday=1)):
            self.assertEqual(archive.verify(self.tmp, report), "verified")
            with patch.object(promotion, "publish") as publish:
                decision = promotion.evaluate(self.tmp, report, {"UCM_RC_PUBLISH": "1"})
                self.assertEqual(decision.get("reason"), "policy-changed")
                publish.assert_not_called()
        for update in ({"releasePolicy": {**policy, "weekday": 1}}, {"exclusive": False},
                       {"configurationSha256": "0"*64}):
            self.assertEqual(archive.verify(self.tmp, {**report, **update}), "incomplete")

    def test_report_verifies_snapshots_including_verifier_without_execution(self):
        import hashlib
        import execution_archive

        folder = self.tmp / "batch.offline"
        directory = folder / "plans/TC-02"
        directory.mkdir(parents=True)
        verifier = directory / "verify.py"
        content = b'raise RuntimeError("do not execute during review")'
        verifier.write_bytes(content)
        profile = dict(id="TC-02", verifier="verify.py", verifier_sha256=hashlib.sha256(content).hexdigest())
        nightly.save(directory / "case.json", profile)
        args = [sys.executable, str(ROOT / "daily.py"), "report", "--archive", str(self.tmp),
                "--batch", folder.name, "--verify"]

        def check(exit_code, verdict):
            run = subprocess.run(args, text=True, capture_output=True, cwd=self.tmp)
            self.assertEqual(run.returncode, exit_code, run.stdout + run.stderr)
            view = json.loads(run.stdout)
            self.assertEqual(view["caseStatus"], verdict)
            self.assertEqual(view["status"], "verified" if exit_code == 0 else "incomplete")
            return view["plans"]

        for verdict in ("failed", "passed"):
            row = dict(status=verdict, planSha256=plans.digest(profile))
            report = dict(batch=folder.name, caseStatus=verdict, enabledCases=["TC-02"], cases={"TC-02": row})
            self.assertTrue(execution_archive.record(folder, report, nightly.save))
            nightly.save(folder / "summary.json", report)
            # A plan alone can document a failure but cannot prove a successful run.
            self.assertEqual(check(2 if verdict == "passed" else 0, verdict), ["TC-02"])
        verifier.write_bytes(b"changed")
        self.assertEqual(check(2, "passed"), [])
        verifier.unlink()
        copy = self.tmp / "copy"
        copy.write_bytes(content)
        verifier.symlink_to(copy)
        self.assertEqual(check(2, "passed"), [])
        verifier.unlink()
        verifier.write_bytes(content)
        nightly.save(directory / "case.json", dict(profile, changed=True))
        self.assertEqual(check(2, "passed"), [])
        nightly.save(folder / "summary.json", dict(report, cases=None))
        check(2, "passed")

    def test_channel_scheme_selects_its_own_proxy_with_bypass(self):
        import notification_channels as channels
        from unittest.mock import Mock

        env = {channels.SWITCH: "test-https"}
        adapter = channels.Channel("test", (), endpoint="https://my.test/messages", label="test")
        proxies = lambda: {"http": "http://plain.test:8080", "https": "https://secure.test:443"}
        with patch.dict(channels.CHANNELS, {"test-https": adapter}):
            for direct, expected in ((True, adapter.endpoint), (False, proxies()["https"])):
                connect = Mock()
                self.assertEqual(channels.probe(env, self.path, connect, proxies, lambda _: direct), [])
                connect.assert_called_once_with(expected, None)
            connect = Mock()
            self.assertEqual(channels.probe(dict(env, UCM_NOTIFY_WHEN="off"), self.path,
                                            connect, proxies, lambda _: False), [])
            connect.assert_not_called()
