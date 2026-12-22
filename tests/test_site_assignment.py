"""Independent case, environment, assignment and observation inputs."""
from contextlib import redirect_stdout
from dataclasses import replace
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
import nightly
import plans
import run_options
import tc02_site
import connector_adapters as connectors
import case_probe
import cache_evidence
import criteria


class Assignments(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "site.json"
        self.base = dict(version=2, environment="a2")
        self.demo = dict(self.base, assignments_file="examples/assignments.yaml")
        self.local = dict(environment="a2", strategy="script", cases=["TC-02"])

    def test_shared_assignment_is_local_and_does_not_expand_the_release_scope(self):
        ordinary = plans.site_config(self.base)
        self.assertEqual(ordinary["enabled_cases"], ["TC-02"])
        for env, mode, cases in (("a2", "script", ["TC-02"]), ("a3", "dsh", ["TC-01", "TC-02", "TC-05"]),
                                 ("a5", "script", ["TC-02"])):
            self.path.write_text(json.dumps(dict(self.demo, environment=env)))
            before = self.path.read_bytes()
            cfg = plans.load(self.path)
            self.assertEqual((cfg["mode"], cfg["enabled_cases"]), (mode, cases))
            self.assertEqual(cfg["assignment"]["cases"], cases)
            self.assertEqual(tc02_site.new_site(self.path)["resources"]["exclusive"], False)
            scoped = run_options.Selection(cases=("TC-05",)).configure(self.path, before)
            self.assertEqual(scoped["enabled_cases"], ["TC-05"])
            self.assertEqual(scoped["scheduled_cases"], cases)
            self.assertEqual(self.path.read_bytes(), before)
            self.assertEqual(set(plans.rules()["wheel_required"]), {"TC-01", "TC-02", "TC-05"})

    def test_all_environment_strategy_pairs_plan_without_hardware_or_network(self):
        identities = set()
        placements = set()
        for environment in ("a2", "a3", "a5"):
            for strategy in ("script", "dsh"):
                assignment = dict(self.local, environment=environment, strategy=strategy)
                cfg = dict(version=2, environment=environment, assignments=[assignment])
                self.path.write_text(json.dumps(cfg))
                stream = io.StringIO()
                with redirect_stdout(stream), patch("subprocess.run", side_effect=AssertionError), \
                        patch("socket.create_connection", side_effect=AssertionError):
                    self.assertEqual(nightly.preview(self.path), 0)
                doc = json.loads(stream.getvalue())
                self.assertEqual((doc["environment"], doc["mode"]), (environment, strategy))
                self.assertEqual(doc["enabledCases"], ["TC-02"])
                self.assertEqual(doc["assignment"]["strategy"], strategy)
                self.assertFalse(doc["errors"])
                self.assertEqual(doc["cases"]["TC-02"]["steps"],
                                 ["download", "install", "start", "write", "restart", "readback"])
                identities.add(doc["caseDefinitionsSha256"])
                placements.add(doc["deploymentSha256"])
        self.assertEqual((len(identities), len(placements)), (1, 3))

    def test_two_stations_same_hardware_and_fail_closed(self):
        entries = [dict(self.local, station="one"), dict(self.local, station="two", cases=["TC-05"], strategy="dsh")]
        for station, case in (("one", "TC-02"), ("two", "TC-05")):
            cfg = plans.site_config(dict(self.base, assignments=entries, station=station))
            self.assertEqual(cfg["enabled_cases"], [case])
        for override in (dict(assignments=entries), dict(assignments=[self.local]*2), dict(assignments=[]),
                         dict(assignments=[dict(self.local, strategy="auto")]), dict(station="one"),
                         dict(assignments=[self.local], mode="dsh"), dict(assignments_file="../.git/config"),
                         dict(assignments=[self.local], enabled_cases=["TC-02"]),
                         dict(enabled_cases=[]), dict(enabled_cases=["TC-99"]), dict(enabled_cases=["TC-01"]*2)):
            with self.subTest(config=override), self.assertRaises(ValueError):
                plans.site_config(dict(self.base, **override))

    def test_manual_selection_precedes_single_image_bootstrap(self):
        read = plans.read
        def multiple(path, raw=None):
            doc = read(path, raw)
            if path.name == "suite.yaml":
                doc.update(enabled_cases=["TC-01", "TC-02"])
            return doc
        with patch.object(plans, "read", multiple), patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "单镜像"):
                tc02_site.bootstrap_case(tc02_site.site_template())
            os.environ["UCM_INSTALL_CASE"] = "TC-02"
            for env in ("a2", "a5"):
                os.environ["UCM_INSTALL_ENVIRONMENT"] = env
                name, cfg, row = tc02_site.bootstrap_case(tc02_site.site_template("--shared"))
                self.assertEqual((name, cfg["enabled_cases"], row["image"]), ("TC-02", ["TC-02"], "minimax"))
            self.assertEqual(plans.site_config(self.base)["enabled_cases"], ["TC-01", "TC-02"])
        self.assertIn("UCM_INSTALL_CASE=TC-02", (ROOT / "deploy/daily/manual-tc02.sh").read_text())

    def test_same_wheel_pin_scope_and_incompatible_mixed_artifacts(self):
        cfg = plans.site_config(dict(self.base, enabled_cases=["TC-02", "TC-01"]))
        tc02_site.validate_wheel_scope(cfg)
        with self.assertRaises(ValueError):
            tc02_site.validate_wheel_scope(dict(cfg, enabled_cases=["TC-02", "TC-04"]))

    def test_identity_separates_hardware_and_alias_from_semantics(self):
        seen, placements = set(), set()
        for env in ("a2", "a3", "a5"):
            for mode in ("script", "dsh"):
                cfg = plans.site_config(dict(self.base, environment=env, mode=mode))
                ids = plans.identities(cfg, b"")
                seen.add(ids["caseDefinitionsSha256"])
                placements.add(ids["deploymentSha256"])
                row = cfg["cases"]["TC-02"]
                cfg["images"]["new"] = cfg["images"][row["image"]]
                row["image"] = "new"
                self.assertEqual(plans.identities(cfg, b""), ids)
                cfg["images"]["new"] = "sha256:" + "a" * 64
                self.assertNotEqual(plans.identities(cfg, b"")["deploymentSha256"], ids["deploymentSha256"])
                row["profile"]["layerwise"] = False
                self.assertNotEqual(plans.identities(cfg, b"")["caseDefinitionsSha256"], ids["caseDefinitionsSha256"])
        self.assertEqual((len(seen), len(placements)), (1, 3))

    def test_execution_instances_have_independent_frozen_profiles(self):
        cfg = plans.site_config(dict(self.base, images={"minimax": "sha256:" + "b" * 64}))
        first, second = [nightly.ExecutionInstance.assemble(cfg, "TC-02", self.path, {}) for _ in range(2)]
        first.row["profile"]["acceptance"]["write"].append("changed")
        self.assertNotIn("changed", second.row["profile"]["acceptance"]["write"])
        self.assertNotIn("changed", cfg["cases"]["TC-02"]["profile"]["acceptance"]["write"])
        report = {"artifacts": {}}
        folder = self.path.parent / "batch.abc"
        second.freeze(folder, cfg, report)
        instance = report["instances"]["TC-02"]
        self.assertEqual(instance["id"], "batch.abc/TC-02")
        self.assertEqual(plans.verify_snapshot(folder, "TC-02", instance["planSha256"]), second.row["profile"])

    def test_metric_rename_is_adapter_only_and_still_requires_proof(self):
        adapter = connectors.CONNECTORS["ucm"]
        pair = ("vllm_ascend", False, None)
        modes = dict(adapter.modes)
        new_metric = "vendor:new_save_bytes"
        modes[pair] = replace(modes[pair], write_metrics=(new_metric,))
        with patch.dict(connectors.CONNECTORS, ucm=replace(adapter, modes=modes)):
            cfg = plans.site_config(self.base)
            self.assertFalse(cfg["errors"])
            case = cfg["cases"]["TC-01"]["profile"]
            self.assertIn("kvclient_write_observed", criteria.required_checks("TC-01", "write", case))
            self.assertEqual(case_probe.counters(new_metric + " 3", connectors.contract(case).write_metrics),
                             {new_metric: 3})
            logs = f"AsuStore::TransProviderBackend to fake. AsuStore::FakeBackendPath to {Path('/cache')}."
            for deltas, ok in (({connectors.WRITE[0]: 12}, False), ({new_metric: 0}, False), ({new_metric: 3}, True)):
                checks, missing = cache_evidence.assess(case, "write", deltas, logs, ["block-save"], ["obj"], Path("/cache"))
                case_probe.evaluate_minimums({"kvclient_write_observed": 2}, deltas, checks, missing,
                                             connectors.contract(case).metrics("write"))
                self.assertEqual(not missing and all(checks.values()), ok)
        self.assertNotIn("ucm:", (plans.CASES / "kvclient/TC-01/case.yaml").read_text())
