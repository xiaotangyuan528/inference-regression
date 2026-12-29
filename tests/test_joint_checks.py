"""Offline combined plans, component failures and independent replay of the frozen evidence."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from test_aisbench import NAME, ROOT, fake_measurement
import batch_view
import dispatch
import images
import nightly
import perf_evidence as proof
import perf_plan
import plans
import promotion
import run_options
import scenarios
import tc02_acceptance
import test_daily_assembly


SITE = ROOT / "config/a2-joint-site.json"


def plan(flags, **overrides):
    data = dict(plans.read(SITE), tests={NAME: flags}, **overrides)
    return run_options.Selection().configure(SITE, json.dumps(data))


class Switches(unittest.TestCase):
    def test_defaults_and_switches(self):
        joint = plan({})["cases"][NAME]
        case = joint["profile"]
        self.assertEqual(scenarios.action_names(case),
                         ("download", "install", "start", "write", "perf_seed", "restart", "readback",
                          "perf_measure", "perf_seed_2", "perf_measure_2"))
        self.assertEqual(joint["timeout_seconds"], 9000 + 4 * 600)
        tasks = plans.read(ROOT / "tasks/daily/profile.json")
        dispatch.bind_steps(tasks, case)
        self.assertEqual(tasks["tasks"]["perf_measure_2"]["producers"]["perf_seed_2"], "perf_seed_2")
        self.assertNotIn("perf_seed", tasks["tasks"]["restart"]["inputs"])
        self.assertIn("write", tasks["tasks"]["readback"]["inputs"])
        standalone = plan({"performance": False})["cases"][NAME]["profile"]
        original = plans.read(SITE)
        del original["tests"]
        self.assertEqual(standalone, plans.site_config(original)["cases"][NAME]["profile"])
        only = plan({"functional": False})["cases"][NAME]["profile"]
        self.assertNotIn("prompt", only)
        self.assertNotIn("readback", scenarios.action_names(only))
        hbm = plan({"functional": False, "performance": {"scenarios": ["hbm"]}})["cases"][NAME]["profile"]
        self.assertEqual(scenarios.action_names(hbm), ("download", "install", "start", "perf_seed", "perf_measure"))
        disabled = {"functional": False, "performance": {"enabled": False}}
        with self.assertRaises(ValueError):
            plan(disabled)
        cfg = plan(disabled, enabled_cases=[NAME, "TC-03"])
        self.assertEqual(cfg["disabledTests"], [NAME])
        self.assertEqual(cfg["enabled_cases"], ["TC-03"])

    def test_no_implicit_fallback_or_unbounded_timeout(self):
        for flags in (None, {"functional": 0}, {"perf": True}, {"performance": "yes"},
                      {"performance": {"timeout_seconds": True}}, {"performance": {"timeout_seconds": 0}},
                      {"performance": {"timeout_seconds": 3601}}, {"performance": {"scenarios": []}},
                      {"performance": {"scenarios": ["hbm", "hbm"]}},
                      {"performance": {"scenarios": ["cold"]}}):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                plan(flags)
        for overrides in ({"mode": "dsh"}, {"environment": "a5"}):
            with self.assertRaises(ValueError):
                plan({}, **overrides)

    def test_prefix_pool_and_image_checks_are_isolated(self):
        case = plan({})["cases"][NAME]["profile"]
        a, b = (perf_plan.corpus_selection(spec) for spec, _, _ in perf_plan.windows(case))
        def ids(selection):
            return {i for group in selection.values() for i in group["corpus_selection"]["values"]}
        self.assertTrue(ids(a).isdisjoint(ids(b)))
        self.assertEqual(len({g["corpus_selection"]["values"][0] for g in a.values()}), 4)
        with patch.object(images.subprocess, "run") as docker:
            images.dependencies("image", case, None)
            command = docker.call_args.args[0]
            self.assertIn("|| echo", command[command.index("-euc") + 1])


class CombinedBatch(unittest.TestCase):
    def setUp(self):
        group = self.group = test_daily_assembly.Mixed()
        self.addCleanup(group.doCleanups)
        group.setUp()
        group.host.fake_measurement = fake_measurement
        group.host.resources.update(launchEnv={}, modelPath="/data/MiniMax", modelVariant="w8a8", weightBytes=12)
        group.site.update(enabled_cases=[NAME], tests={NAME: {}})

    def launch(self, code=0):
        with redirect_stdout(io.StringIO()):
            self.batch = self.group.launch(code)
        self.row = self.batch["cases"][NAME]
        self.run = Path(self.row["session"]) / self.row["runId"]
        self.out = self.run / "output"
        return batch_view.review(self.group.folder, self.batch)

    def test_replay_and_measurements(self):
        view = self.launch()
        self.assertEqual((view["status"], view["caseStatus"], view["trial"]), ("verified", "passed", False))
        self.assertEqual(view["functionalEvidence"], [NAME])
        self.assertEqual(view["resourcesReleased"], [NAME])
        self.assertEqual(view["testStatus"][NAME], dict(functional="passed", external="passed", hbm="passed"))
        metrics = view["performanceEvidence"][NAME]
        for tier in ("external", "hbm"):
            self.assertEqual(metrics[tier]["totalTokensPerSecondPerNpu"], 1536)
            self.assertEqual(metrics[tier]["cache"]["vllmTokens"][tier], 9216)
            self.assertEqual(metrics[tier]["cache"]["totalHitRate"], 0.9)
        perf = self.out / "perf_measure"
        changes = [(perf / "observations.json", "external-seed.bin", "cached.bin"),
                   (perf / "metrics-after.txt", proof.READ[0] + " 9219", proof.READ[0] + " 128"),
                   (perf / "metrics-after.txt", proof.HBM + " 0", proof.HBM + " 128"),
                   (perf / "metrics-after.txt", proof.VLLM_PROMPTS + " 10240", proof.VLLM_PROMPTS + " 512"),
                   (self.out / "readback" / "io.json", "cached.bin", "external-seed.bin"),
                   (self.out / "readback-engine.log", "Init", "Fake"),
                   (self.out / "wheel-result.json", self.group.wheel["sha256"], "f"*64)]
        for path, src, dst in changes:
            with self.subTest(path=path, src=src):
                data = path.read_text()
                self.assertIn(src, data)
                path.write_text(data.replace(src, dst))
                try:
                    self.assertEqual(batch_view.review(self.group.folder, self.batch)["status"], "incomplete")
                finally:
                    path.write_text(data)

    def test_previous_readback_cannot_be_credited_to_the_external_measurement(self):
        self.launch()
        profile = plans.read(self.run.parent / "case.json")
        base = self.out / "perf_measure" / "metrics-before.txt"
        end = base.with_name("metrics-after.txt")
        # 1024 tokens from the previous functional read, 8192 actual instead of 9216.
        def replace_hits(path, hits):
            other = [s for s in path.read_text().splitlines()
                     if s.split()[0] not in (proof.READ[0], proof.evidence.EXTERNAL)]
            if hits is not None:
                other.extend(f"{key} {hits}" for key in (proof.READ[0], proof.evidence.EXTERNAL))
            path.write_text("\n".join(other) + "\n")
        replace_hits(self.out / "readback" / "metrics-after.txt", 1024)
        replace_hits(end, 9216)
        for value in (None, 0, 1024):
            with self.subTest(before=value), self.assertRaises(ValueError):
                replace_hits(base, value)
                proof.report_for(self.out, profile, "perf_measure")
        replace_hits(end, 10240)
        report = proof.report_for(self.out, profile, "perf_measure")
        self.assertEqual(report["measurement"]["cache"]["ucmHitRate"], 0.9)
        # Functional read completed but its final metrics endpoint returned 503.
        (self.out / "readback" / "metrics-after.txt").unlink()
        replace_hits(base, None)
        replace_hits(end, 9216)
        with self.assertRaisesRegex(ValueError, "missing cache baseline"):
            proof.report_for(self.out, profile, "perf_measure")

    def test_performance_only_is_not_functional_evidence(self):
        self.group.site["tests"][NAME] = {"functional": False}
        view = self.launch()
        self.assertEqual((view["status"], view["functionalEvidence"]), ("verified", []))
        with self.assertRaisesRegex(ValueError, "requires cache write"):
            promotion.verify_wheel_case(self.group.folder, NAME, self.row, self.group.wheel, mode="script")

    def test_scheduled_perf_only_cannot_pass_site_functional_acceptance(self):
        group = self.group
        group.site["tests"][NAME] = {"functional": False}
        group.env.update(INVOCATION_ID="f" * 32, TRIGGER_UNIT="kvclient-daily.timer",
                         TRIGGER_TIMER_REALTIME_USEC=str(int(group.start * 1e6)))
        view = self.launch()
        self.assertEqual(view["functionalEvidence"], [])
        with patch.dict(os.environ, group.env), patch.object(tc02_acceptance, "timer_matches", return_value=True):
            result = tc02_acceptance.check(group.layout.archive, group.host.path)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["reason"], "functional-test-disabled")
        self.assertEqual(result["functionalStatus"], "disabled")

    def fail(self, step, code):
        simulate = self.group.host.fake
        def failed(cmd, env):
            result = simulate(cmd, env)
            run = nightly.progress.identify(Path(env["UCM_SESSION_INDEX"]), "script")
            report = plans.read(run / "result.json")
            state = "failed" if code == 1 else "incomplete"
            report.update(status=state, exitCode=code)
            for f in run.glob("decision-*.json"):
                f.unlink()
            index = 0
            for spec in plans.read(run / "manifest.json")["workflow"]:
                key = spec["id"]
                entry = report["steps"][key]
                if any(report["steps"][k]["state"] != "succeeded" for k in spec["needs"]):
                    entry["state"] = "skipped"
                else:
                    nightly.save(run / f"decision-{index}.json", dict(action="run", step=key))
                    index += 1
                    if key == step:
                        entry.update(state=state, exitCode=code)
                nightly.save(run / (key + ".json"), entry)
            nightly.save(run / "result.json", report)
            (run.parent / "exit-code").write_text(str(code))
            nightly.save(run.parent / "daily-result.json", dict(runId=run.name, mode="script", exitCode=code,
                                                                status=state, phase=step))
            result.returncode = code
            return result
        return patch.object(self.group.host, "fake", side_effect=failed)

    def test_missing_seed_keeps_functional_and_independent_hbm(self):
        with self.fail("perf_seed", 2):
            view = self.launch(2)
        self.assertEqual((view["status"], view["caseStatus"]), ("verified", "incomplete"))
        self.assertEqual(view["testStatus"][NAME], dict(functional="passed", external="incomplete", hbm="passed"))
        self.assertEqual(list(view["performanceEvidence"][NAME]), ["hbm"])
        self.assertEqual(view["functionalEvidence"], [NAME])
        (self.out / "write" / "response-1.json").write_text("{}")
        self.assertEqual(batch_view.review(self.group.folder, self.batch)["status"], "incomplete")

    def test_functional_failure_preserves_metrics_without_passing(self):
        with self.fail("write", 1):
            view = self.launch(1)
        self.assertEqual((view["status"], view["caseStatus"]), ("verified", "failed"))
        self.assertEqual(view["testStatus"][NAME], dict(functional="failed", external="passed", hbm="passed"))
        self.assertEqual(view["functionalEvidence"], [])
        self.assertEqual(set(view["performanceEvidence"][NAME]), {"external", "hbm"})
        (self.run / "decision-0.json").write_text("{}")
        self.assertEqual(batch_view.review(self.group.folder, self.batch)["status"], "incomplete")
