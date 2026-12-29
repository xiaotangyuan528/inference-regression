"""Replay an AISBench measurement from local files. No AISBench or hardware imports."""
import csv
import hashlib
import json
import math
from pathlib import Path
import re

import cache_evidence as evidence
from connector_adapters import READ, WRITE, contract
from perf_plan import CHECKS, combined, corpus_selection, directory, validate_workload, window, windows
import plans
from scenarios import invocation, invocations

HBM = "ucm:gpu_hbm_hit_tokens_total"
QUERIES = "ucm:total_prefix_query_tokens_total"
SUCCESS = "vllm:request_success_total"
VLLM_PROMPTS = "vllm:prompt_tokens_total"
VLLM_HITS = "vllm:prefix_cache_hits_total"
TRACKED = (HBM, QUERIES, SUCCESS)
OPTIONAL = (VLLM_PROMPTS, VLLM_HITS, evidence.EXTERNAL)


class FailedCheck(ValueError):
    """A complete observation which contradicts the requested behavior."""


def check(ok, detail):
    if not ok:
        raise FailedCheck("AISBench: " + detail)


def require(ok, detail):
    if not ok:
        raise ValueError("AISBench: " + detail)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepared(folder, spec):
    receipt = plans.read(folder / "client.json")
    stamp = receipt["timestamp"]
    require(re.fullmatch(r"[0-9]{8}_[0-9]{6}", stamp), "invalid execution timestamp")
    base = folder / ("inputs_" + stamp) / "result" / ("kvclient_" + stamp)
    path = base.with_suffix(".manifest.json")
    manifest = plans.read(path)
    prefix = manifest["prefix_cache"]
    n = spec["num_request"]
    tokens = spec["input_len"] * spec["hit_rate"]
    require(manifest["status"] == "prepared" and manifest["scenario_sha256"] == sha(folder / "scenario.json")
            and manifest["corpus_sha256"] == spec["corpusSha256"]
            and manifest["effective_config"]["run"]["random_seed"] == spec["random_seed"]
            and manifest["tokenizer"]["block_size"] == spec["block_size"]
            and manifest["requests"]["count"] == n and manifest["dp"]["size"] == 1
            and prefix["validation_status"] == "PASS" and prefix["target_reachable"] is True
            and prefix["theoretical_hit_rate"] == spec["hit_rate"],
            "unreachable prefix target, different tokenizer, workload or corpus")
    for kind in ("requests", "full"):
        require(sha(base.with_suffix("." + kind + ".jsonl")) == manifest["artifacts"][kind]["sha256"],
                "changed prepared " + kind)
    seeds = manifest["warmup"]["plan"]
    groups = {item["group_id"]: item for item in seeds}
    pairs = receipt["pairs"]
    require(len(seeds) == len(groups) == len(pairs) == n and len({p[2] for p in pairs}) == n,
            "expected one seed per independent prefix group")
    if combined(spec):
        require(manifest["effective_config"]["prefix_cache"]["groups"]["overrides"] == corpus_selection(spec),
                "unexpected corpus partition")
    if combined(spec) and spec["cache"] == "hbm" and "external" in spec["scenarios"]:
        other = folder.parent / "external" / "client.json"
        if other.exists():
            previous = {p[2] for p in plans.read(other)["pairs"]}
            require(previous.isdisjoint(p[2] for p in pairs), "cache block reused across measurements")
    prompts, prefixes = [], set()
    with base.with_suffix(".full.jsonl").open("rb") as stream, base.with_suffix(".requests.jsonl").open("rb") as requests:
        for pair, line in zip(pairs, stream):
            row = plans.read(path, line)
            seed = groups.pop(row["group_id"], None)
            require(seed and seed["dp_rank"] == 0 and row["dp_rank"] in (None, 0)
                    and seed["prompt"] != row["question"]
                    and plans.read(path, requests.readline())["question"] == row["question"]
                    and pair[:2] == [hashlib.sha256(s.encode()).hexdigest() for s in (seed["prompt"], row["question"])]
                    and seed["max_tokens"] == 1 and seed["included_in_formal_statistics"] is False
                    and row["shared_prefix_tokens"] == seed["shared_prefix_tokens"] == tokens
                    and seed["input_tokens"] == row["actual_input_tokens"] == spec["input_len"]
                    and row["max_tokens"] == spec["output_len"], "invalid prefix group or request lengths")
            prompts.append(row["question"])
            prefixes.add(row["canonical_prefix_sha256"])
        require(not stream.readline() and not requests.readline(), "unexpected extra request")
    require(not groups and len(set(prompts)) == n and (not tokens or len(prefixes) == n),
            "missing or repeated formal requests or shared prefixes")
    return dict(requestsSha256=plans.digest(prompts), seedsSha256=plans.digest(seeds),
                tokenizer=manifest["tokenizer"]["fingerprint_sha256"], versions=receipt["versions"],
                preparedRate=prefix["theoretical_hit_rate"], manifestSha256=sha(path)), prompts


def number(value, unit=""):
    text = str(value)
    if unit:
        require(text.endswith(" " + unit), "unexpected metric units")
        text = text[:-len(unit)-1]
    result = float(text)
    require(math.isfinite(result) and result >= 0, "invalid metric")
    return result


def verify_rates(common, duration, n, size, out):
    """AISBench rounds both duration (ms) and each whole-run rate to four decimals."""
    totals = {"Request Throughput": n, "Output Token Throughput": n * out,
              "Total Token Throughput": n * (size + out)}
    if "Input Token Throughput" in common:
        totals["Input Token Throughput"] = n * size
    rates = {}
    epsilon = 0.000050001
    low, high = duration - epsilon, duration + epsilon
    require(low > 0, "invalid benchmark duration")
    for key, count in totals.items():
        rate = number(common[key], "req/s" if key == "Request Throughput" else "token/s")
        require(rate > epsilon, "empty " + key)
        # All rates must be possible for the same duration, even near a rounding boundary.
        low = max(low, count * 1000 / (rate + epsilon))
        high = min(high, count * 1000 / (rate - epsilon))
        require(low <= high, key + " conflicts with request count, token totals or duration")
        if key != "Input Token Throughput":
            rates[key] = rate
    return rates


def metrics(folder, spec, prompts):
    """Use whole-run throughput from JSON, never the CSV's mean per-request throughput."""
    path, = (folder / "results").glob("*/performances/service/kvclient.json")
    table, details = path.with_suffix(".csv"), path.with_name("kvclient_details.jsonl")
    common = {k: row["total"] for k, row in plans.read(path).items()}
    n, size, out = spec["num_request"], spec["input_len"], spec["output_len"]
    check(common["Failed Requests"] == 0, "AISBench reported failed requests")
    require(common["Total Requests"] == common["Success Requests"] == n
            and common["Max Concurrency"] == spec["concurrency"]
            and common["Total Input Tokens"] == n * size and common["Total Generated Tokens"] == n * out,
            "incomplete requests, concurrency or token totals")
    pending = dict(enumerate(prompts))
    with details.open("rb") as stream:
        for line in stream:
            row = plans.read(path, line)
            require(type(row["id"]) is int and row["id"] in pending and row["input"] == pending.pop(row["id"])
                    and row["success"] is True and not row["error_info"] and row["prediction"]
                    and row["extra_details_data"].get("sse_complete") is True
                    and row["input_tokens"] == size and row["output_tokens"] == out,
                    "wrong payload, empty response or incorrect token counts")
    require(not pending, "missing request details")
    with table.open(encoding="utf-8-sig", newline="") as stream:
        rows = [r for r in csv.DictReader(stream) if r["Stage"] == "total"]
    stats = {r["Performance Parameters"]: r for r in rows}
    require(len(stats) == len(rows), "duplicate total rows")
    for key, expected in (("InputTokens", size), ("OutputTokens", out)):
        require(int(stats[key]["N"]) == n and all(number(stats[key][k]) == expected for k in ("Min", "Max", "Average")),
                "unexpected " + key)
    result = {}
    for key in ("TTFT", "TPOT", "E2EL", "ITL"):
        row = stats[key]
        require(int(row["N"]) == n, "incomplete stream samples for " + key)
        result[key] = values = {k: number(row[k], "ms") for k in ("Average", "P90", "P99")}
        lower, upper = number(row["Min"], "ms"), number(row["Max"], "ms")
        require(lower <= values["P90"] <= values["P99"] <= upper and lower <= values["Average"] <= upper,
                "inconsistent latency summary for " + key)
    ttft, tpot, e2el = (result[k]["Average"] for k in ("TTFT", "TPOT", "E2EL"))
    # Fixed output count per request. Client averages are rounded to 0.0001 s (0.1 ms).
    require(min(ttft, tpot, e2el) > 0 and abs(e2el - ttft - (out - 1) * tpot) <= 0.050001 * (out + 1),
            "inconsistent TTFT, TPOT and end-to-end duration")
    per_request = stats["OutputTokenThroughput"]
    mean_rate = number(per_request["Average"], "token/s")
    duration = number(common["Benchmark Duration"], "ms")
    require(int(per_request["N"]) == n and mean_rate, "empty benchmark")
    throughput = verify_rates(common, duration, n, size, out)
    return dict(success=n, failed=0, latencyMs=result, throughput=throughput,
                meanRequestOutputTokensPerSecond=mean_rate, durationMs=duration,
                reportSha256=[sha(p) for p in (path, table, details)])


def snapshot(out, label):
    data = (out / f"metrics-{label}.txt").read_text(encoding="utf-8")
    files = json.loads((out / f"files-{label}.json").read_bytes())
    require(isinstance(files, list) and all(isinstance(f, str) and f.endswith(".bin") for f in files)
            and len(files) == len(set(files)), "invalid FAKE object inventory")
    return evidence.counters(data, TRACKED + OPTIONAL), set(files)


def check_baseline(output, profile, node, first, last):
    # New labels can legitimately appear on the first request of a fresh engine.
    # On a reused engine a missing series is not a measured zero.
    reused = False
    for earlier in invocations(profile):
        if earlier.step == node.step:
            break
        if earlier.engine_log != node.engine_log:
            continue
        folder = output / earlier.step
        path = folder / "metrics-after.txt"
        if path.is_file():
            prior = evidence.counters(path.read_text(encoding="utf-8"), TRACKED + OPTIONAL)
            evidence.difference(prior, first)  # Reject missing or regressing series across windows.
            reused = True
        elif (folder / "metrics-before.txt").is_file() or (folder / "response-1.json").is_file():
            # The request may have finished even when the following /metrics scrape failed.
            reused = True
    if not reused:
        return
    for key in last.keys() - first.keys():
        if key.partition("{")[0] in (HBM, QUERIES, READ[0], *OPTIONAL) and last[key]:
            raise ValueError("AISBench: missing cache baseline for " + key)


def cache_report(output, node, spec, seed_step, profile):
    out = output / node.step
    obs = plans.read(out / "observations.json")
    engine = obs["engineBefore"]
    require(engine == obs["engineAfter"] and re.fullmatch(r"[1-9]\d*:\d+", engine),
            "engine changed inside the measurement")
    first, initial = snapshot(out, "before")
    last, final = snapshot(out, "after")
    if combined(spec):
        check_baseline(output, profile, node, first, last)
    diff = evidence.difference(first, last)
    required = {*TRACKED, *READ, *WRITE}
    require(required <= diff.keys(), "missing counters " + ", ".join(sorted(required - diff.keys())))
    require(diff[SUCCESS] == spec["num_request"], "unexpected completed request count")
    if combined(spec):
        evidence.check_window(output, node.engine_log, obs["logs"])
        logs = ""
    else:
        log = node.engine_log
        sources = [output / (log + ".log"), *sorted((output / (log + "-ucm")).rglob("*.log*"))]
        logs = "\n".join(f.read_text(encoding="utf-8", errors="replace") for f in sources if f.is_file())
        require(evidence.LAYERWISE_CONNECTOR.search(logs) and evidence.fake_configured(logs, output / "cache"),
                "missing layerwise ASU FAKE connector or wrong cache path")
    check(evidence.clean(diff, logs), "cache operation failed")
    local, external = diff[HBM], diff[READ[0]]
    queries = diff[QUERIES]
    require(queries == spec["num_request"] * spec["input_len"] and local + external <= queries,
            "incomplete token coverage or invalid hit counts")
    reads = set(obs["readObjects"])
    require(reads <= initial, "read object absent at start")
    # The layer hook also runs on misses. Its call count alone cannot prove a load.
    no_read = not (reads or external or diff[READ[1]] or diff.get(evidence.EXTERNAL))
    seed = node.action == "perf_seed"
    target = spec["cache"]
    if seed or target == "cold":
        require(combined(spec) or not initial, "expected an empty cache")
        check(not local and no_read, "unexpected hit while seeding or measuring a cold request")
        check(initial < final and all(diff[k] > 0 for k in WRITE), "no distinct KV Client FAKE write")
    else:
        seed_dir = output / seed_step
        previous = plans.read(seed_dir / "observations.json")["engineAfter"]
        seeded, visible = snapshot(seed_dir, "after")
        _, existing = snapshot(seed_dir, "before")
        written = visible - existing
        evidence.require_written_objects(written, initial)
        expected = int(spec["input_len"] * spec["hit_rate"]) * spec["num_request"]
        if target == "hbm":
            require(seeded == first and visible == initial, "HBM counters or objects changed after seeding")
            check(previous == engine and local == expected and no_read, "expected HBM only on the original engine")
        else:
            check(target == "external" and previous != engine and local == 0 and external == expected
                  and reads and reads <= written and all(diff[k] > 0 for k in READ),
                  "expected only this seed's external FAKE reads after engine restart")
    hashes = {name: sha(out / name) for name in ("metrics-before.txt", "metrics-after.txt",
              "files-before.json", "files-after.json", "observations.json")}
    result = dict(engine=engine, newObjects=len(final-initial), readObjects=len(reads), deltas=diff, rawSha256=hashes,
                  hbmHitRate=local / queries, ucmHitRate=external / queries, totalHitRate=(local+external) / queries)
    if combined(spec):
        # Record the kit's vLLM counters separately. Missing is different from a measured zero.
        result["vllmTokens"] = dict(zip(("prompt", "hbm", "external"), (diff.get(k) for k in OPTIONAL)))
        for key, expected in zip(OPTIONAL, (queries, local, external)):
            if key in diff:
                require(diff[key] == expected, "vLLM and UCM counters disagree on " + key)
    return result


def report_for(output, profile, step):
    node = invocation(profile, step)
    spec, seed = window(profile, step)
    require(contract(profile).collector == "native_layers" and profile["backend"] == "FAKE"
            and profile.get("data_parallel_size", 1) == 1 and (profile["scenario"] == "aisbench"
            or (combined(spec) and spec["functional"] and profile.get("prompt"))),
            "unexpected performance profile")
    meta = {"cache", "workload", "client", "corpusSha256", "version", "functional", "scenarios", "timeout_seconds"}
    data = {k: v for k, v in spec.items() if k not in meta}
    validate_workload(data, profile["max_model_len"], spec["cache"])
    folder = directory(output, spec)
    inputs, prompts = prepared(folder, spec)
    observed = cache_report(output, node, spec, seed, profile)
    result = dict(inputs=inputs, cache=observed, clientReceiptSha256=sha(folder / "client.json"))
    if node.action == "perf_measure":
        result.update(metrics(folder, spec, prompts))
    checks = {key: True for key in sorted(CHECKS[node.action])}
    return dict(case_id=profile["id"], stepId=step, checked=len(checks), passed=len(checks), failed=0,
                checks=checks, measurement=result)


def verify_window(output, profile, seed, measure):
    for step in (seed, measure):
        if not step:
            continue
        saved = plans.read(output / step / "test-report.json")
        require(plans.digest(saved) == plans.digest(report_for(output, profile, step)),
                "changed " + step + " evidence")
    return saved["measurement"]


def verify(output, profile):
    results = {spec["cache"]: verify_window(output, profile, seed, measure)
               for spec, seed, measure in windows(profile)}
    require(results, "no measurement")
    return results if combined(profile["performance"]) else next(iter(results.values()))
