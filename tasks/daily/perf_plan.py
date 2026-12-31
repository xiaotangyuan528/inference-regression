"""Freeze a named, opt-in AISBench workload without changing the functional case."""
import hashlib
from pathlib import Path

import connector_adapters
from engine_adapters import DEFAULT_MAX_SEQS
from scenarios import PERF_STEPS, combined, combined_workflow, workflow, verb

CLIENT = "637bf6a9442fb3bbfa988cfd2c1a29b6c6e8be7b"
CORPUS = "3730d312f6e3440559ace48831e51066acaca737f6eabec99bccb9e4b3c39d14"
CORPUS_ROWS = 1319  # Pinned GSM8K test split, zero-based JSONL line indices.
# Keep the A2 joint profile stable when the client workload changes.
SHARED_BLOCK_SIZE = 128
ISOLATED_MAX_SEQS = 2
CHECKS = {
    "perf_seed": {"written", "isolated", "no_cache_errors"},
    "perf_measure": {"requests_complete", "cache_source", "no_cache_errors"},
}


def validate_workload(data, limit, cache):
    """Use full-block prefixes with at least one private block per request."""
    bounds = {"input_len": (1, limit), "output_len": (2, limit), "num_request": (1, 1024),
              "concurrency": (1, 1024), "random_seed": (0, 2**32 - 1), "block_size": (1, limit)}
    if not isinstance(data, dict) or set(data) != set(bounds) | {"hit_rate"}:
        raise ValueError("Invalid performance workload fields")
    for key, (low, high) in bounds.items():
        if type(data[key]) is not int or not low <= data[key] <= high:
            raise ValueError(f"Invalid performance {key}, expected {low}..{high}")
    size, block, rate = data["input_len"], data["block_size"], data["hit_rate"]
    if size + data["output_len"] > limit or data["concurrency"] > data["num_request"]:
        raise ValueError("Workload exceeds max_model_len or concurrency exceeds num_request")
    if block & (block - 1) or type(rate) not in (int, float) or not 0 <= rate < 1:
        raise ValueError("Expected a power-of-two block_size and 0 <= hit_rate < 1")
    prefix = size * rate
    if prefix % block or prefix + block > size or (not prefix and cache != "cold"):
        raise ValueError("Choose a reachable block-aligned prefix, leaving one private block. Only cold permits zero")


def workload_for(cfg, case, cache, workload):
    import plans

    if (cfg.get("version") != 2 or plans.execution_mode(cfg) != "script" or cfg.get("environment") != "a2"
            or cache not in PERF_STEPS or not isinstance(workload, str) or not plans.NAME.fullmatch(workload)):
        raise ValueError("性能测试目前仅支持 A2 Script 和已命名的工作负载")
    options = case.get("engine_options", {})
    if (case.get("backend") != "FAKE" or case.get("data_parallel_size", 1) != 1
            or case.get("engine") != "vllm_ascend" or connector_adapters.contract(case).collector != "native_layers"
            or options.get("prefix_caching", True) is not True):
        raise ValueError("性能测试需要启用前缀缓存的 vLLM-Ascend、UCM 逐层模式、FAKE 和 DP1")
    data = plans.read(plans.beneath(Path(cfg["test_root"]), "common", "performance", workload + ".yaml"))
    validate_workload(data, case["max_model_len"], cache)
    return dict(data, workload=workload, client=CLIENT, corpusSha256=CORPUS)


def bind(case, spec, graph, functional):
    profile = dict(case)
    if not functional:
        for field in ("verifier", "verifier_sha256", "prompt", "minimum_deltas", "max_answer_tokens"):
            profile.pop(field, None)
        profile.update(scenario="aisbench", dataset="gsm8k", acceptance={})
    phases = {verb(s["id"]) for s in graph}
    # Client concurrency controls request submission only. Shared runs keep
    # the functional engine limit; standalone runs retain the two-sequence preset.
    profile.setdefault("max_num_seqs", DEFAULT_MAX_SEQS if functional else ISOLATED_MAX_SEQS)
    options = dict(case.get("engine_options", {}))
    block = options.setdefault("block_size", SHARED_BLOCK_SIZE if functional else spec["block_size"])
    if block != spec["block_size"]:
        raise ValueError("工作负载 block_size 与引擎配置冲突")
    profile.update(performance=spec, workflow=graph, engine_options=options,
                   acceptance={**profile["acceptance"], **{k: sorted(v) for k, v in CHECKS.items() if k in phases}})
    return profile


def configure(cfg, name, cache, workload):
    """Explicit --perf is a single measurement trial, independent of the scheduled plan."""
    if name not in cfg["cases"]:
        raise ValueError(cfg.get("errors", {}).get(name, "未找到性能试跑用例"))
    row = cfg["cases"][name]
    case = row["profile"]
    spec = dict(workload_for(cfg, case, cache, workload), cache=cache)
    row["profile"] = bind(case, spec, workflow(PERF_STEPS[cache], performance=cache), False)
    return spec


def test_options(raw):
    """Absent site entry preserves the old plan. An explicit entry opts into both checks."""
    import plans
    plans.keys(raw, {"functional", "performance"}, "tests")
    enabled = {}
    for key in ("functional", "performance"):
        item = raw.get(key, True)
        fields = {"enabled"}
        if key == "performance":
            fields |= {"workload", "scenarios", "timeout_seconds"}
        if isinstance(item, dict):
            plans.keys(item, fields, key)
            item = item.get("enabled", True)
        if type(item) is not bool:
            raise ValueError(f"tests.{key}.enabled 必须是布尔值")
        enabled[key] = item
    perf = raw.get("performance", {})
    return enabled["functional"], (perf if isinstance(perf, dict) else {}) if enabled["performance"] else None


def select_tests(cfg, tests, *, tolerant):
    """Resolve the switches before opening any case-local input."""
    import plans
    plans.keys(tests, set(cfg["catalog"]), "tests")
    selected, disabled = {}, []
    for name, raw in tests.items():
        try:
            functional, perf = test_options(raw)
        except ValueError as exc:
            if not tolerant:
                raise
            cfg["errors"][name] = str(exc)
            continue
        if not functional and perf is None:
            disabled.append(name)
        elif perf is not None:
            selected[name] = (functional, perf)
    if disabled:
        cfg["disabledTests"] = sorted(disabled)
        cfg["enabled_cases"] = [n for n in cfg["enabled_cases"] if n not in disabled]
        if not cfg["enabled_cases"]:
            raise ValueError("功能和性能均关闭，本站没有可执行用例")
    return selected


def configure_site(cfg, tests, *, tolerant):
    """Bind only supported performance windows, independently of functional inputs."""
    import runtime_limits
    for name, (functional, perf) in tests.items():
        if name not in cfg["cases"]:
            continue  # A common model, resource or engine failure blocks both tests.
        row = cfg["cases"][name]
        case = row["profile"]
        functional = functional and "functional" not in case.get("test_issues", {})
        try:
            if functional and case["workflow"] != workflow(["start", "write", "restart", "readback"]):
                raise ValueError("联合模式需要标准的写入、重启和回读场景")
            targets = perf.get("scenarios", ["external", "hbm"])
            if targets == ["hbm", "external"]:
                targets = ["external", "hbm"]
            spec = dict(workload_for(cfg, case, "external", perf.get("workload", "prefix90")),
                        version=2, functional=functional, scenarios=targets,
                        timeout_seconds=perf.get("timeout_seconds", 600))
            graph = combined_workflow(spec)
            if spec["num_request"] * len(targets) > CORPUS_ROWS:
                raise ValueError("独立前缀数量超过当前 GSM8K 语料行数")
            profile = bind(case, spec, graph, functional)
            limits = runtime_limits.resolve({**cfg["defaults"], **row})
            if spec["timeout_seconds"] > limits["step_seconds"]:
                raise ValueError("性能步骤超时不能超过站点 step_seconds")
            # Preserve the full pre-existing functional budget and the independent cleanup reserve.
            extra = sum(step.get("timeoutMs", 0) // 1000 for step in graph)
            result = dict(row, profile=profile, timeout_seconds=limits["timeout_seconds"] + extra)
            runtime_limits.resolve({**cfg["defaults"], **result})
            cfg["cases"][name] = result
        except (ValueError, KeyError, OSError, TypeError) as exc:
            if not tolerant:
                raise
            if functional and cfg["mode"] == "script" and cfg["environment"] == "a2":
                # Keep the exact functional workflow and budget. A requested test
                # that could not be planned must still prevent a green batch.
                case["test_issues"] = {"performance": str(exc)}
            else:
                issues = case.get("test_issues", {})
                cfg["errors"][name] = " / ".join([*issues.values(), str(exc)])
                cfg["cases"].pop(name)


def windows(profile):
    """Map the actual measurement to its seed and isolated directory, including older trials."""
    spec = profile["performance"]
    if not combined(spec):
        yield spec, "perf_seed" if spec["cache"] != "cold" else None, "perf_measure"
        return
    for i, cache in enumerate(spec["scenarios"]):
        suffix = "_2" if i else ""
        yield dict(spec, cache=cache), "perf_seed" + suffix, "perf_measure" + suffix


def corpus_selection(spec):
    """Partition the pinned rows by tier, then select a different starting row for each group."""
    tiers = spec["scenarios"]
    seed = spec["random_seed"]
    rows = sorted(range(CORPUS_ROWS), key=lambda i: hashlib.sha256(f"{seed}:{i}".encode()).digest())
    pool = rows[tiers.index(spec["cache"])::len(tiers)]
    return {f"group-{i}": {"corpus_selection": {"mode": "indices", "values": [pool[i], pool[(i+1) % len(pool)]]}}
            for i in range(spec["num_request"])}


def window(profile, step):
    for spec, seed, measure in windows(profile):
        if step in (seed, measure):
            return spec, seed
    raise ValueError("Unplanned performance action")


def directory(output, spec):
    base = output / "aisbench"
    return base / spec["cache"] if combined(spec) else base
