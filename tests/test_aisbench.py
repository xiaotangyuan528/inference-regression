"""Offline AISBench trial boundary. Fake only the client, model, device and GitHub responses."""
import argparse
import hashlib
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts/daily"), str(ROOT / "tasks/daily")]
import batch_view
import case_evidence
import dispatch
import engine_adapters
import fake_store
import images
import nightly
import perf_client
import perf_evidence as proof
import perf_plan
import plans
import run_options
import scenarios
import test_daily_assembly

NAME = "TC-02"
SITE = ROOT / "config/a2-site.json"


def select(cache, **kw):
    return run_options.Selection(cases=(NAME,), perf=cache, **kw)


def profile(cache):
    return select(cache).configure(SITE, SITE.read_bytes())["cases"][NAME]["profile"]


def lines(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def fake_client(output, case):
    """Tiny examples of the files emitted by the pinned client, never timing baselines."""
    folder = perf_plan.directory(output, case["performance"])
    stamp = "20261229_120000"
    base = folder / ("inputs_" + stamp) / "result" / ("kvclient_" + stamp)
    base.parent.mkdir(parents=True)
    spec = case["performance"]
    n, size, out = spec["num_request"], spec["input_len"], spec["output_len"]
    cfg = perf_client.scenario(case, "http://127.0.0.1:18081", folder)
    nightly.save(folder / "scenario.json", cfg)
    label = spec["cache"] if scenarios.combined(spec) else ""
    prefix = int(size * spec["hit_rate"])
    seeds = [dict(dp_rank=0, group_id=i, prompt=f"{label}seed-{i}", input_tokens=size, max_tokens=1,
                  shared_prefix_tokens=prefix, included_in_formal_statistics=False) for i in range(n)]
    rows = [dict(group_id=i, question=f"{label}query-{i}", actual_input_tokens=size, max_tokens=out,
                 shared_prefix_tokens=prefix, canonical_prefix_sha256=plans.digest(i), dp_rank=None) for i in range(n)]
    pairs = [[hashlib.sha256(s.encode()).hexdigest() for s in (a["prompt"], b["question"], label + str(i))]
             for i, (a, b) in enumerate(zip(seeds, rows))]
    nightly.save(folder / "client.json", dict(timestamp=stamp, versions={"tokenizers": "fixture"}, pairs=pairs))
    files = {}
    for kind in ("requests", "full"):
        path = base.with_suffix("." + kind + ".jsonl")
        lines(path, rows)
        files[kind] = dict(sha256=proof.sha(path))
    nightly.save(base.with_suffix(".manifest.json"), dict(
        status="prepared", effective_config=cfg, scenario_sha256=proof.sha(folder / "scenario.json"),
        corpus_sha256=spec["corpusSha256"], dp={"size": 1}, requests={"count": n}, artifacts=files,
        tokenizer=dict(block_size=spec["block_size"], fingerprint_sha256="a"*64),
        prefix_cache=dict(validation_status="PASS", target_reachable=True, theoretical_hit_rate=spec["hit_rate"]),
        warmup=dict(plan=seeds)))
    result = folder / "results" / stamp / "performances/service"
    result.mkdir(parents=True)
    vals = {"Total Requests": n, "Success Requests": n, "Failed Requests": 0, "Max Concurrency": spec["concurrency"],
            "Total Input Tokens": n*size, "Total Generated Tokens": n*out, "Benchmark Duration": "1000 ms",
            "Request Throughput": f"{n} req/s", "Output Token Throughput": f"{n*out} token/s",
            "Total Token Throughput": f"{n*(size+out)} token/s"}
    nightly.save(result / "kvclient.json", {k: dict(total=v) for k, v in vals.items()})
    (result / "kvclient.csv").write_text(
        "Performance Parameters,Stage,Average,Min,Max,P90,P99,N\n"
        + "".join(f"{k},total,{v},{v},{v},{v},{v},{n}\n"
                  for k, v in dict(TTFT="10 ms", TPOT="1 ms", E2EL=f"{10 + out - 1} ms", ITL="1 ms",
                                   InputTokens=size, OutputTokens=out, OutputTokenThroughput="12 token/s").items()))
    lines(result / "kvclient_details.jsonl",
          [dict(id=i, input=rows[i]["question"], success=True, error_info="", prediction="ok",
                input_tokens=size, output_tokens=out, extra_details_data={"sse_complete": True})
           for i in reversed(range(n))])


def fake_measurement(output, case):
    fake_store.prepare(ROOT / "tasks/daily/fake.yaml", output / "ucm.yaml",
                       output.parents[1] / "case.json", str(output / "cache"))
    joint = scenarios.combined(case["performance"])
    for spec, _, _ in perf_plan.windows(case):
        fake_client(output, dict(case, performance=spec))
    samples = {k: 0 for k in (*proof.TRACKED, *proof.READ, *proof.WRITE)}
    if joint:
        samples.update(dict.fromkeys(proof.OPTIONAL, 0))
    files = []
    previous = ""
    for node in scenarios.invocations(case):
        step = node.step
        if node.action not in scenarios.REPORTS:
            continue
        name, out = node.engine_log, output / step
        if name != previous:
            samples = dict.fromkeys(samples, 0)
            previous = name
            (output / (name + ".log")).write_text("Init UCMLayerWiseConnector\nAsuStore::TransProviderBackend to fake.\n"
                                                   f"AsuStore::FakeBackendPath to {output / 'cache'}.\n")
        _, _, span = proof.evidence.log_window(output, name, {})
        if node.action in ("write", "readback"):
            if node.action == "write":
                files.append("cached.bin")
            samples.update(proof.evidence.counters((out / "metrics-after.txt").read_text()))
            for source, dest in zip((proof.QUERIES, proof.HBM, proof.READ[0]), proof.OPTIONAL):
                samples[dest] = samples[source]
            nightly.save(out / "io.json", dict(plans.read(out / "io.json"), logs=span))
            continue
        out.mkdir()
        spec, _ = perf_plan.window(case, step)
        target, n = spec["cache"], spec["num_request"]
        cold = node.action == "perf_seed" or target == "cold"
        external = not cold and target == "external"
        engine = "2:500" if name.startswith("readback") else "1:150"
        key = target + "-seed.bin" if joint else "seed.bin"
        for tag in ("before", "after"):
            if tag == "after":
                samples[proof.SUCCESS] += n
                samples[proof.QUERIES] += n * spec["input_len"]
                samples[proof.READ[2]] += 8  # The wait hook is called even on a miss.
                if cold:
                    files.append(key)
                    for k in proof.WRITE:
                        samples[k] += 5
                else:
                    samples[proof.READ[0] if external else proof.HBM] += int(spec["input_len"] * spec["hit_rate"]) * n
                    if external:
                        samples[proof.READ[1]] += 512
                if joint:
                    for source, dest in zip((proof.QUERIES, proof.HBM, proof.READ[0]), proof.OPTIONAL):
                        samples[dest] = samples[source]
            (out / f"metrics-{tag}.txt").write_text("".join(f"{k} {v}\n" for k, v in samples.items()))
            nightly.save(out / f"files-{tag}.json", files)
        nightly.save(out / "observations.json", dict(engineBefore=engine, engineAfter=engine, logs=span,
                                                      readObjects=[key] if external else []))
        nightly.save(out / "test-report.json", proof.report_for(output, case, step))


class Workload(unittest.TestCase):
    def test_plans_keep_the_functional_workflow_and_handoffs_separate(self):
        default = run_options.Selection().configure(SITE, SITE.read_bytes())["cases"][NAME]["profile"]
        self.assertNotIn("performance", default)
        self.assertEqual(scenarios.report_phases(default), ("write", "readback"))
        for cache, steps in scenarios.PERF_STEPS.items():
            case = profile(cache)
            self.assertTrue(select(cache).trial)
            self.assertEqual(scenarios.action_names(case), ("download", "install", *steps))
            self.assertNotIn("prompt", case)
            self.assertIn(["--max-num-seqs", "2"], [a for a, _ in engine_adapters.required_flags(case)])
            tasks = plans.read(ROOT / "tasks/daily/profile.json")
            dispatch.bind_steps(tasks, case)
            self.assertEqual("perf_seed" in tasks["tasks"]["perf_measure"]["inputs"], cache != "cold")
            if cache == "external":
                self.assertIn("perf_seed", tasks["tasks"]["restart"]["inputs"])
        with self.assertRaises(ValueError):
            scenarios.workflow(["start", "write", "perf_measure"])

    def test_reject_formal_ambiguous_and_unsupported_invocations(self):
        parser = argparse.ArgumentParser()
        run_options.arguments(parser)
        for args in (["--perf", "cold"], ["--perf", "hbm", "--group", "kvclient/g"],
                     ["--perf", "cold", "--case", NAME, "--case", "TC-03"],
                     ["--workload", "smoke"], ["--workload", ""]):
            with self.assertRaises(ValueError):
                run_options.parse(parser.parse_args(args))
        for cfg in (dict(mode="dsh"), dict(environment="a5")):
            with self.assertRaises(ValueError):
                select("cold").configure(SITE, json.dumps(dict(plans.read(SITE), **cfg)))
        with self.assertRaises(ValueError):
            run_options.Selection(cases=("TC-03",), perf="external").configure(SITE, SITE.read_bytes())
        with self.assertRaises(ValueError):
            select("cold", workload="../other").configure(SITE, SITE.read_bytes())

    def test_boundaries_and_nominal_prefix_alignment(self):
        data = plans.read(ROOT / "testcases/common/performance/smoke.yaml")
        perf_plan.validate_workload(dict(data, hit_rate=0), 4096, "cold")
        for error in (dict(input_len=65536), dict(hit_rate=0), dict(hit_rate=1), dict(hit_rate=0.123),
                      dict(num_request=0), dict(concurrency=5), dict(block_size=0), dict(output_len=1),
                      dict(random_seed=False), dict(extra_args=["--config"])):
            with self.assertRaises(ValueError):
                perf_plan.validate_workload({**data, **error}, 4096, "external")
        s = perf_client.scenario(dict(profile("external"), model_path="/models/daily"), "http://127.0.0.1:10000", ROOT)
        self.assertEqual(s["aisbench"]["model"]["retry"], 1)
        self.assertEqual(s["aisbench"]["extra_args"]["--num-warmups"], 0)
        self.assertEqual(s["prefix_cache"]["groups"]["count"], data["num_request"])

    def test_each_preseed_matches_its_own_token_blocks(self):
        plan = [dict(group_id=i, prompt=text) for i, text in enumerate(("ab34", "cd56"))]
        manifest = dict(tokenizer=dict(block_size=2), warmup=dict(plan=plan))
        rows = [dict(group_id=i, actual_input_tokens=4, shared_prefix_tokens=2, question=text)
                for i, text in enumerate(("ab78", "cd90"))]
        self.assertEqual(len(perf_client.prefix_pairs(manifest, rows, list)), 2)
        plan[0]["prompt"], plan[1]["prompt"] = plan[1]["prompt"], plan[0]["prompt"]
        with self.assertRaises(ValueError):
            perf_client.prefix_pairs(manifest, rows, list)
        plan[0]["prompt"], rows[0]["question"] = "ab34", "ab78"
        rows[1]["question"] = "ab90"
        with self.assertRaises(ValueError):
            perf_client.prefix_pairs(manifest, rows, list)

    def test_only_perf_image_preflight_requires_the_client(self):
        with patch.object(images.subprocess, "run") as docker:
            case = profile("cold")
            images.dependencies("image", case, None)
            args = docker.call_args.args[0]
            self.assertIn(perf_plan.CORPUS, args[args.index("-euc") + 1])
            self.assertIn("--read-only", args)
            self.assertNotIn("--device", args)
            case.pop("performance")
            images.dependencies("image", case, None)
            self.assertNotIn(perf_plan.CORPUS, str(docker.call_args))


class Audit(unittest.TestCase):
    def setUp(self):
        host = self.host = test_daily_assembly.Mixed()
        self.addCleanup(host.doCleanups)
        host.setUp()
        host.host.fake_measurement = fake_measurement
        host.host.resources.update(launchEnv={}, modelPath="/data/MiniMax", modelVariant="w8a8", weightBytes=12)
        host.env.update(UCM_DAILY_NIGHTLY_DISPATCH="1", UCM_NOTIFY_WHEN="always",
                        UCM_AUTO_BUILD="1", UCM_RC_PUBLISH="1")

    def run_trial(self, cache):
        with patch.object(nightly, "notify", side_effect=AssertionError("unexpected delivery")), redirect_stdout(io.StringIO()):
            batch = self.host.launch(options=select(cache))
        folder = self.host.folder
        result = batch_view.review(folder, batch)
        self.assertEqual((result["status"], result["caseStatus"]), ("verified", "passed"))
        self.assertEqual(result["functionalEvidence"], [])
        self.assertEqual(result["resourcesReleased"], [NAME])
        self.assertEqual((result["notification"], result["rc"]), ("disabled", "not-applicable"))
        row = batch["cases"][NAME]
        self.run_dir = Path(row["session"]) / row["runId"]
        self.output = self.run_dir / "output"
        self.batch = batch
        self.perf = result["performanceEvidence"][NAME]
        self.profile = plans.read(self.run_dir.parent / "case.json")

    def test_three_sources_one_comparison_key_and_no_promotion(self):
        keys = set()
        for mode in ("cold", "hbm", "external"):
            self.run_trial(mode)
            measured = self.perf
            self.assertEqual(measured["cache"]["hbmHitRate"], 0.5 if mode == "hbm" else 0)
            self.assertEqual(measured["cache"]["ucmHitRate"], 0.5 if mode == "external" else 0)
            self.assertEqual(measured["throughput"]["Output Token Throughput"], 512)
            self.assertEqual(measured["meanRequestOutputTokensPerSecond"], 12)
            self.assertEqual(measured["latencyMs"]["TTFT"]["Average"], 10)
            keys.add(measured["comparisonKey"])
        self.assertEqual(len(keys), 1)
        self.assertEqual(self.host.calls, [NAME]*3)
        changed = dict(self.batch, trial=False)
        changed.pop("performance")
        self.assertEqual(batch_view.review(self.host.folder, changed)["functionalEvidence"], [])
        self.assertEqual(batch_view.review(self.host.folder, changed)["status"], "incomplete")

    def test_failing_trial_never_sends_or_builds(self):
        self.host.failures[NAME] = ValueError("blocked")
        with patch.object(nightly, "notify", side_effect=AssertionError("unexpected delivery")), redirect_stdout(io.StringIO()):
            batch = self.host.launch(2, options=select("hbm"))
        self.assertFalse(self.host.calls)
        self.assertEqual(batch["notification"]["state"], "disabled")
        self.assertTrue(batch["trial"])
        self.assertEqual(batch["rc"]["status"], "not-applicable")

    def test_throughput_must_have_one_possible_unrounded_duration(self):
        for seconds in (0.008333333333, 2.200038149, 510.7):
            rates = {"Request Throughput": f"{4 / seconds:.4f} req/s",
                     "Input Token Throughput": f"{10240 / seconds:.4f} token/s",
                     "Output Token Throughput": f"{2048 / seconds:.4f} token/s",
                     "Total Token Throughput": f"{12288 / seconds:.4f} token/s"}
            duration = round(seconds * 1000, 4)
            proof.verify_rates(rates, duration, 4, 2560, 512)
            for key in rates:
                unit = rates[key].split()[1]
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, "conflicts"):
                    proof.verify_rates({**rates, key: f"999999999 {unit}"}, duration, 4, 2560, 512)

    def test_recheck_raw_measurement_and_cache_proof(self):
        self.run_trial("external")
        out = self.output / "perf_measure"
        table, = self.output.glob("aisbench/results/*/performances/service/kvclient.csv")
        details = table.with_name("kvclient_details.jsonl")
        observations = out / "observations.json"
        counters = out / "metrics-after.txt"
        before = out / "metrics-before.txt"
        for path, src, dst in (
            (table.with_suffix(".json"), "8704 token/s", "999999999 token/s"),
            (table.with_suffix(".json"), "1000 ms", "2000 ms"),
            (table, "10 ms,10 ms,10 ms,10 ms,10 ms", "10 ms,10 ms,10 ms,90 ms,10 ms"),
            (table, "10 ms", "0 ms"), (table, "1 ms", "0 ms"), (table, "137 ms", "500 ms"),
            (table, "10 ms", "NaN ms"), (details, '"sse_complete": true', '"sse_complete": false'),
            (details, '"id": 0', '"id": 1'), (details, '"prediction": "ok"', '"prediction": ""'),
            (counters, proof.HBM + " 0", proof.HBM + " 1"), (counters, proof.READ[1] + " 512", proof.READ[1] + " 0"),
            (counters, proof.SUCCESS + " 4", proof.SUCCESS + " 5"), (before, proof.QUERIES + " 0", proof.QUERIES + " 9999"),
            (counters, proof.QUERIES, "missing"), (observations, "2:500", "1:150"),
            (observations, "seed.bin", "new.bin"), (out / "files-before.json", "seed.bin", "missing.bin")):
            with self.subTest(file=path, source=src):
                original = path.read_text()
                self.assertIn(src, original)
                path.write_text(original.replace(src, dst))
                try:
                    with self.assertRaises(ValueError):
                        proof.report_for(self.output, self.profile, "perf_measure")
                    self.assertEqual(batch_view.review(self.host.folder, self.batch)["status"], "incomplete")
                finally:
                    path.write_text(original)
        self.assertEqual(batch_view.review(self.host.folder, self.batch)["status"], "verified")

    def test_different_wheel_or_realized_budget_changes_comparison_key(self):
        self.run_trial("hbm")
        result = proof.verify(self.output, self.profile)
        resources = self.batch["cases"][NAME]["resources"]
        for update in (dict(cardModels={"0": "other"}), dict(launchEnv={"HCCL_BUFFSIZE": "256"})):
            other = case_evidence.performance_result(self.run_dir, self.profile, result, dict(resources, **update))
            self.assertNotEqual(other["comparisonKey"], self.perf["comparisonKey"])
        for path, old, new in ((self.output / "wheel-result.json", self.host.wheel["sha256"], "9"*64),
                               (self.output / "write-engine-argv.json", "0.85", "0.81")):
            content = path.read_text()
            self.assertIn(old, content)
            path.write_text(content.replace(old, new))
            key = case_evidence.performance_result(self.run_dir, self.profile, result, resources)["comparisonKey"]
            self.assertNotEqual(key, self.perf["comparisonKey"])
            path.write_text(content)

    def test_reject_partial_coverage_and_between_window_reset(self):
        self.run_trial("hbm")
        for phase in ("perf_seed", "perf_measure"):
            file = self.output / phase / "metrics-after.txt"
            original = file.read_bytes()
            with self.subTest(phase=phase):
                partial = original.decode().replace(proof.QUERIES + " 8192", proof.QUERIES + " 2048")
                partial = partial.replace(proof.QUERIES + " 16384", proof.QUERIES + " 10240")
                file.write_text(partial.replace(proof.HBM + " 4096", proof.HBM + " 1024"))
                with self.assertRaisesRegex(ValueError, "coverage"):
                    proof.report_for(self.output, self.profile, phase)
                file.write_bytes(original)
        for side, value in (("before", "0"), ("after", "4")):
            path = self.output / "perf_measure" / f"metrics-{side}.txt"
            old = "4" if side == "before" else "8"
            path.write_text(path.read_text().replace(proof.SUCCESS + " " + old, proof.SUCCESS + " " + value))
        with self.assertRaisesRegex(ValueError, "changed after seeding"):
            proof.report_for(self.output, self.profile, "perf_measure")

    def test_raw_snapshot_changes_cannot_hide_behind_equal_deltas(self):
        self.run_trial("cold")
        for side in ("before", "after"):
            file = self.output / "perf_measure" / f"metrics-{side}.txt"
            file.write_text(file.read_text().replace(proof.QUERIES + " ", proof.QUERIES + '{rank="1"} '))
        with self.assertRaisesRegex(ValueError, "changed perf_measure evidence"):
            proof.verify(self.output, self.profile)
