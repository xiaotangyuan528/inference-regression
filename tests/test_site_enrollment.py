"""Expand one deployed site without changing the default suite or running inference."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import tc02_site as site
import inspect_models
import nightly
import run_options


class Enrollment(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.current = Path(tmp.name) / "nightly.json"
        self.proposed = self.current.with_name("proposed.json")
        self.template = ROOT / "config/a5-ucm-site.json"
        self.dual = json.loads(self.template.read_bytes())
        original = json.loads(self.template.read_bytes())
        original.pop("enabled_cases")
        self.image = original["images"].pop("deepseek-v41")
        self.model = original["models"].pop("DeepSeek-V4.1-Flash")
        self.current.write_bytes(json.dumps(original).encode())
        self.original = self.current.read_bytes()
        catalog = patch.object(site.images.Catalog, "prepare")
        self.probe = catalog.start()
        self.addCleanup(catalog.stop)
        models = patch.object(site.preflight, "check_model", side_effect=lambda row, *_: (dict(row["profile"], model_variant=row["variant"]), 1))
        self.inspect = models.start()
        self.addCleanup(models.stop)

    def add(self, name="TC-01"):
        site.add_case(self.current, self.proposed, name, self.image, self.model)

    def preview(self, path, *cases):
        env = dict(UCM_DAILY_WHEEL_CHANNEL="nightly", UCM_NOTIFY_WHEN="off",
                   UCM_AUTO_BUILD="0", UCM_RC_PUBLISH="0")
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            status = nightly.preview(path, env=env, options=run_options.Selection(cases=cases))
        result = json.loads(stream.getvalue())
        self.assertEqual((status, result["errors"]), (0, {}))
        return result

    def test_ordered_plan_upgrades_dual_without_changing_settings_and_is_idempotent(self):
        plan = site.plans.read(ROOT / "config/sites/a5-daily.json")
        saved = dict(self.dual, build_wait_seconds=14400, build_poll_seconds=300,
                     workspace={"root": "/home"})
        original = json.dumps(saved).encode()
        self.current.write_bytes(original)
        daily = self.current.with_name("daily.env")
        env = b"UCM_DAILY_WHEEL_CHANNEL='nightly'\nUCM_DAILY_NIGHTLY_DISPATCH='1'\n"
        daily.write_bytes(env)
        daily.chmod(0o600)
        order = ["TC-01", "TC-02", "TC-03", "TC-04"]
        with patch.object(site.images, "probe_master") as master:
            site.site_plan(self.current, self.proposed, "a5-daily")
            self.assertEqual([call.args[0] for call in master.call_args_list],
                             [plan["images"][k] for k in ("vllm", "sglang-mooncake")])
            self.assertEqual(self.current.read_bytes(), original)
            self.assertEqual(daily.read_bytes(), env)
            self.assertEqual([c.args[1] for c in self.inspect.call_args_list], order)
            expected = {**plan, "build_wait_seconds": 14400, "build_poll_seconds": 300,
                        "workspace": saved["workspace"]}
            self.assertEqual(json.loads(self.proposed.read_bytes()), expected)
            proposed = self.preview(self.proposed)
            self.assertEqual(proposed["scheduledCases"], order)
            self.assertEqual(proposed["enabledCases"], order)
            self.assertEqual(proposed["mode"], "script")
            self.assertEqual(proposed["executionPolicy"], "assigned")
            with self.assertRaisesRegex(ValueError, "execution_order"):
                site.plans.site_config(dict(expected, execution_order="typo"))
            self.assertFalse(proposed["trial"])
            self.assertEqual([proposed["cases"][k]["artifact"] for k in order],
                             ["wheel", "wheel", "mooncake", "mooncake"])
            self.assertEqual(proposed["cases"]["TC-04"]["model"], proposed["cases"]["TC-01"]["model"])
            self.assertEqual(proposed["cases"]["TC-04"]["transferMode"], "direct_prefetch")
            self.current.write_bytes(self.proposed.read_bytes())
            self.proposed.unlink()
            site.site_plan(self.current, self.proposed, "a5-daily")
            self.assertEqual(self.proposed.read_bytes(), self.current.read_bytes())

    def test_upgrade_from_three_preserves_site_if_sglang_master_is_missing(self):
        plan = site.plans.read(ROOT / "config/sites/a5-daily.json")
        before = json.loads(json.dumps(plan))
        before["enabled_cases"].remove("TC-04")
        del before["images"]["sglang-mooncake"]
        original = json.dumps(before).encode()
        self.current.write_bytes(original)
        with patch.dict(os.environ, {"UCM_DAILY_WHEEL_CHANNEL": "nightly"}, clear=True):
            with patch.object(site.images, "probe_master", side_effect=[None, ValueError("Master unavailable")]):
                with self.assertRaisesRegex(ValueError, "TC-04.*Master unavailable"):
                    site.site_plan(self.current, self.proposed, "a5-daily")
            self.assertFalse(self.proposed.exists())
            self.assertEqual(self.current.read_bytes(), original)
            with patch.object(site.images, "probe_master"):
                site.site_plan(self.current, self.proposed, "a5-daily")
            self.assertEqual(json.loads(self.proposed.read_bytes()), plan)

    def test_existing_installers_do_not_require_an_extra_channel_flag(self):
        for template in ("sites/a5-daily.json", "single-image-site.json", "a2-joint-site.json"):
            with self.subTest(template=template):
                cfg = site.plans.site_config(site.new_site(ROOT / "config" / template))
                site.verify_install_pins({}, cfg)
                site.verify_install_pins({"UCM_DAILY_WHEEL_CHANNEL": "nightly"}, cfg)

    def single_station(self):
        old = site.plans.read(ROOT / "config/single-image-site.json")
        daily = site.plans.read(ROOT / "config/a2-site.json")
        cfg = site.plans.site_config(daily)
        old["images"] = {cfg["cases"][name]["image"]: "sha256:" + str(i) * 64
                         for i, name in enumerate(cfg["enabled_cases"], 1)}
        old["models"]["MiniMax-M2.7"] = "/data/current-minimax"
        return old, daily

    def test_existing_single_station_needs_explicit_enrollment_and_complete_bindings(self):
        old, daily = self.single_station()
        original = json.dumps(old).encode()
        self.current.write_bytes(original)
        with patch.dict(os.environ, clear=True), patch.object(site.images, "probe_master") as master:
            with self.assertRaisesRegex(ValueError, "Nightly"):
                site.site_plan(self.current, self.proposed, "a2-daily")
            self.assertFalse(self.proposed.exists())
            os.environ["UCM_DAILY_WHEEL_CHANNEL"] = "nightly"
            site.check_upgrade(self.current, self.proposed)
            for key in ("a2-joint-daily", "single-image-daily"):
                with self.assertRaisesRegex(ValueError, "没有该站点清单"):
                    site.site_plan(self.current, self.proposed, key)
            self.assertFalse(self.proposed.exists())
            self.assertEqual(self.preview(self.current)["enabledCases"], ["TC-02"])
            site.site_plan(self.current, self.proposed, "a2-daily")
            self.assertEqual(self.current.read_bytes(), original)
            self.assertEqual(self.preview(self.proposed)["enabledCases"], daily["enabled_cases"])
            new = site.plans.read(self.proposed)
            self.assertEqual(new["profile_set"], daily["profile_set"])
            self.assertEqual((new["images"], new["models"]), (old["images"], old["models"]))
            self.assertEqual(master.call_count, 2)
            self.proposed.unlink()
            for broken in (dict(old, images={}), dict(old, profile_set="modelslim-w4a8"),
                           dict(old, enabled_cases=["TC-01", "TC-02"])):
                raw = json.dumps(broken).encode()
                self.current.write_bytes(raw)
                with self.subTest(keys=list(broken)), self.assertRaises(ValueError):
                    site.site_plan(self.current, self.proposed, "a2-daily")
                self.assertFalse(self.proposed.exists())
                self.assertEqual(self.current.read_bytes(), raw)

    def test_only_unused_installer_placeholder_allows_enrollment_and_reapplication(self):
        old, daily = self.single_station()
        path = self.current.with_name("mooncake.json")
        sample = (ROOT / "deploy/daily/mooncake.example.json").read_bytes()
        old["mooncake"] = str(path)
        self.current.write_text(json.dumps(old))
        with patch.dict(os.environ, {"UCM_DAILY_WHEEL_CHANNEL": "nightly"}, clear=True), \
                patch.object(site.images, "probe_master"):
            for content in (None, sample + b" "):
                if content is not None:
                    path.write_bytes(content)
                with self.assertRaisesRegex(ValueError, "Master"):
                    site.site_plan(self.current, self.proposed, "a2-daily")
                self.assertFalse(self.proposed.exists())
            if os.name == "posix":
                path.unlink()
                other = path.with_name("external.json")
                other.write_bytes(sample)
                for link in (os.symlink, os.link):
                    link(other, path)
                    with self.subTest(link=link), self.assertRaisesRegex(ValueError, "Master"):
                        site.site_plan(self.current, self.proposed, "a2-daily")
                    path.unlink()
                    self.assertEqual(other.read_bytes(), sample)
            path.write_bytes(sample)
            site.site_plan(self.current, self.proposed, "a2-daily")
            self.proposed.replace(self.current)
            site.site_plan(self.current, self.proposed, "a2-daily")
            self.assertEqual(self.proposed.read_bytes(), self.current.read_bytes())
            self.assertEqual(path.read_bytes(), sample)
            self.proposed.unlink()
            active = dict(daily, images=old["images"], mooncake=str(path))
            del active["artifacts"]["mooncake"]["master"]
            self.current.write_text(json.dumps(active))
            with self.assertRaisesRegex(ValueError, "Master"):
                site.site_plan(self.current, self.proposed, "a2-daily")
            self.assertFalse(self.proposed.exists())

    def test_explicit_plan_requires_effective_cases_and_preserves_existing_switches(self):
        old, daily = self.single_station()
        off = {"functional": False, "performance": {"enabled": False}}
        with patch.dict(os.environ, {"UCM_DAILY_WHEEL_CHANNEL": "nightly"}, clear=True), \
                patch.object(site.images, "probe_master"):
            for case, options in (("TC-03", off), ("TC-02", {"functional": False})):
                before = json.dumps(dict(old, tests={case: options})).encode()
                self.current.write_bytes(before)
                with self.subTest(case=case), self.assertRaisesRegex(ValueError, case):
                    site.site_plan(self.current, self.proposed, "a2-daily")
                self.assertFalse(self.proposed.exists())
                self.assertEqual(self.current.read_bytes(), before)
            joint = site.plans.read(ROOT / "config/a2-joint-site.json")["tests"]
            self.current.write_text(json.dumps(dict(old, tests=joint)))
            site.site_plan(self.current, self.proposed, "a2-daily")
            self.assertEqual(site.plans.read(self.proposed)["tests"], joint)
            # A custom site can still disable a row. Check exactly what a run would mount.
            self.current.write_text(json.dumps(dict(daily, tests={"TC-03": off})))
            inspected = inspect_models.configuration("a2", self.current, enabled=True)
            self.assertEqual(inspected["enabled_cases"], self.preview(self.current)["enabledCases"])
            self.assertEqual(inspected["enabled_cases"], ["TC-01", "TC-02", "TC-04"])

    def test_explicit_nightly_refuses_conflicting_follow_before_saving(self):
        old, daily = self.single_station()
        path = self.current.with_name("daily.env")
        raw = b"UCM_DAILY_WHEEL_CHANNEL='nightly'\n"
        path.write_bytes(raw)
        path.chmod(0o600)
        self.current.write_text(json.dumps(dict(daily, images=old["images"])))
        for call in (lambda: site.settings(path, "--follow-latest"),
                     lambda: site.check_upgrade(self.current, self.proposed, "--follow-latest"),
                     lambda: site.site_plan(self.current, self.proposed, "a2-daily", "--follow-latest")):
            with self.subTest(call=call), self.assertRaisesRegex(ValueError, "Nightly"):
                call()
            self.assertEqual(path.read_bytes(), raw)
            self.assertFalse(self.proposed.exists())

    def test_site_plan_fails_closed_before_switch(self):
        for key in ("../a5-daily", "a5-daily.json", "/tmp/config", "", "unknown"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                site.site_plan(self.current, self.proposed, key)
        for changes in (dict(environment="a2"), dict(mode="dsh"), dict(resources={"exclusive": True}),
                        dict(assignments_file="/tmp/unauthorized"), dict(enabled_cases=["TC-05"]),
                        dict(images={"minimax": "sha256:" + "e"*64}),
                        dict(models={"MiniMax-M2.7": "/other"}),
                        dict(mooncake="/external.json"),
                        dict(artifacts={"mooncake": {"source": "candidate"}})):
            original = json.dumps(dict(self.dual, **changes)).encode()
            self.current.write_bytes(original)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                site.site_plan(self.current, self.proposed, "a5-daily")
            self.assertFalse(self.proposed.exists())
            self.assertEqual(self.current.read_bytes(), original)
        self.probe.assert_not_called()
        original = json.dumps(self.dual).encode()
        self.current.write_bytes(original)
        with patch.dict(os.environ, {"UCM_DAILY_WHEEL_CHANNEL": "nightly"}, clear=True), \
                patch.object(site.images, "probe_master", side_effect=ValueError("Master unavailable")):
            with self.assertRaisesRegex(ValueError, "TC-03.*Master unavailable"):
                site.site_plan(self.current, self.proposed, "a5-daily")
        self.assertFalse(self.proposed.exists())
        self.assertEqual(self.current.read_bytes(), original)

    def test_default_site_is_unchanged_and_explicit_pair_keeps_order(self):
        before = self.preview(self.current)
        self.assertEqual(before["enabledCases"], ["TC-02"])
        self.add()
        self.assertEqual(self.current.read_bytes(), self.original)
        self.assertEqual(json.loads(self.proposed.read_bytes()), self.dual)
        self.assertEqual([c.args[:2] for c in self.probe.call_args_list],
                         [(self.dual["images"]["minimax"], None), (self.image, None)])
        self.assertEqual([c.args[1] for c in self.inspect.call_args_list], ["TC-02", "TC-01"])
        after = self.preview(self.proposed)
        self.assertEqual(after["selection"]["source"], "nightly")
        self.assertEqual(after["mode"], "script")
        self.assertEqual(after["missingReleaseCases"], ["TC-05"])
        self.assertEqual(after["scheduledCases"], ["TC-02", "TC-01"])
        self.assertEqual(after["enabledCases"], after["scheduledCases"])
        self.assertEqual(before["cases"]["TC-02"], after["cases"]["TC-02"])
        for name, tp, dp, shm, transfer in (("TC-02", 8, 1, "32g", "layerwise"), ("TC-01", 1, 8, "512g", "block")):
            row = after["cases"][name]
            self.assertEqual((row["tpSize"], row["dpSize"], row["shmSize"], row["transferMode"]),
                             (tp, dp, shm, transfer))
            self.assertTrue(row["imagePinConfigured"])
            self.assertFalse(row["exclusive"])
            self.assertEqual(row["steps"], ["download", "install", "start", "write", "restart", "readback"])
            one = self.preview(self.proposed, name)
            self.assertEqual(one["enabledCases"], [name])
            self.assertEqual(one["scheduledCases"], after["scheduledCases"])
        self.assertEqual(self.preview(self.current), before)

    def test_repeated_add_keeps_existing_site_bytes_and_checks_both_images(self):
        old = json.dumps(self.dual).encode()
        self.current.write_bytes(old)
        self.add()
        self.assertEqual(self.proposed.read_bytes(), old)
        self.assertEqual(self.probe.call_count, 2)
        self.assertEqual(self.inspect.call_count, 2)

    def test_respects_assignment_and_rejects_conflicting_model_or_image(self):
        for change in (dict(assignments=[dict(strategy="script", environment="a5", cases=["TC-02"])]),
                       dict(assignments_file="/tmp/no-file"),
                       dict(images={"deepseek-v41": "sha256:"+"5"*64}),
                       dict(models={"DeepSeek-V4.1-Flash": "/other"})):
            data = json.loads(self.original)
            data.update(change)
            self.current.write_bytes(json.dumps(data).encode())
            with self.assertRaises(ValueError):
                self.add()
            self.assertFalse(self.proposed.exists())
        self.probe.assert_not_called()

    def test_explicit_plugin_enrollment_requires_its_own_images_models_and_pins(self):
        data = json.loads((ROOT / "config/trials/a5-assembly.json").read_bytes())
        original = json.dumps(dict(self.dual, artifacts=data["artifacts"])).encode()
        self.current.write_bytes(original)
        pin = data["images"]["vllm"]
        args = self.current, self.proposed, "TC-03", pin, data["models"]["GLM-5.3-Flash"]
        with patch.dict(os.environ, dict(UCM_DAILY_WHEEL_CHANNEL="nightly"), clear=True):
            with patch.object(site.images, "probe_master", side_effect=ValueError("Master unavailable")):
                with self.assertRaisesRegex(ValueError, "TC-03.*Master unavailable"):
                    site.add_case(*args)
                self.assertFalse(self.proposed.exists())
            with patch.object(site.images, "probe_master") as master:
                site.add_case(*args)
                master.assert_called_once_with(pin)
            cfg = site.plans.load(self.proposed)
            policies = site.validate_nightly_scope(cfg, os.environ)
            self.assertEqual(policies["wheel"]["source"], "nightly")
            self.assertEqual(policies["mooncake"]["version"], "0.1.0rc4")
            self.assertEqual(cfg["enabled_cases"], data["enabled_cases"])
            with patch.object(site.images, "probe_master") as master:
                site.check_upgrade(self.proposed, self.current.with_name("upgrade.json"))
                master.assert_called_once_with(pin)
        self.assertEqual(self.current.read_bytes(), original)
        self.assertEqual(self.preview(self.proposed)["artifactProvider"], "mixed")

    def test_enrollment_checks_installed_policy_before_applying_requested_switch(self):
        data = json.loads((ROOT / "config/trials/a5-assembly.json").read_bytes())
        original = json.dumps(dict(self.dual, artifacts={"mooncake": data["artifacts"]["mooncake"]})).encode()
        self.current.write_bytes(original)
        target = self.current.with_name("daily.env")
        raw = b"# private settings\nUCM_DAILY_REPLAY_WHEEL='0.1.0rc13'\nUCM_DAILY_INSECURE_DOWNLOADS=1\n"
        args = self.current, self.proposed, "TC-03", data["images"]["vllm"], data["models"]["GLM-5.3-Flash"]
        target.write_bytes(raw)
        target.chmod(0o600)
        with patch.dict(os.environ, {}, clear=True), patch.object(site.images, "probe_master") as probe:
            with self.assertRaisesRegex(ValueError, "固定 Wheel"):
                site.add_case(*args)
            with self.assertRaisesRegex(ValueError, "固定 Wheel"):
                site.add_case(*args, "--pin-wheel", "0.1.0rc13")
            self.assertFalse(self.proposed.exists())
            self.inspect.assert_not_called()
            probe.assert_not_called()
            site.add_case(*args, "--nightly")
            probe.assert_called_once()
        self.assertEqual(json.loads(self.proposed.read_bytes())["enabled_cases"], data["enabled_cases"])
        self.assertEqual(self.current.read_bytes(), original)
        self.assertEqual(target.read_bytes(), raw)

    def test_site_policy_uses_real_service_channel_not_exported_login_settings(self):
        target = self.current.with_name("daily.env")
        target.write_text("# UCM_DAILY_REPLAY_WHEEL=ignored\nUCM_DAILY_WHEEL_CHANNEL=\"nightly\"\n"
                          "UCM_DAILY_INSECURE_DOWNLOADS=1\nUCM_DAILY_GITHUB_TOKEN_FILE=/private/unused\n")
        target.chmod(0o600)
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "Nightly") as rejected:
                self.add()
            self.assertNotIn("private", str(rejected.exception))
            self.assertFalse(self.proposed.exists())
        target.write_text("UCM_DAILY_WHEEL_CHANNEL='nightly'\nUCM_DAILY_INSECURE_DOWNLOADS=0\n")
        with patch.dict(os.environ, {"UCM_DAILY_WHEEL_CHANNEL": "wrong"}, clear=True):
            self.add()
        self.assertEqual(json.loads(self.proposed.read_bytes())["enabled_cases"], ["TC-02", "TC-01"])

    def test_unknown_case_and_plugin_cannot_silently_expand_wheel_site(self):
        for name in ("TC-999", "TC-03"):
            with self.assertRaises(ValueError):
                self.add(name)
            self.assertFalse(self.proposed.exists())
        self.probe.assert_not_called()

    def test_broken_second_image_or_model_produces_no_proposal(self):
        self.probe.side_effect = [None, ValueError("wrong image")]
        with self.assertRaisesRegex(ValueError, "TC-01.*deepseek-v41"):
            self.add()
        self.assertFalse(self.proposed.exists())
        self.probe.side_effect = None
        self.inspect.side_effect = [({"tensor_parallel_size": 8}, 100), site.Problems(["no model"])]
        with self.assertRaises(site.Problems):
            self.add()
        self.assertFalse(self.proposed.exists())
        self.assertEqual(self.original, self.current.read_bytes())
