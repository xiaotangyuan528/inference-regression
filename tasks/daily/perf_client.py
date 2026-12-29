"""Run the pinned AISBench client in its own interpreter, without resetting the engine."""
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import sys

ROOT = Path("/opt/kvclient-aisbench")
PYTHON = ROOT / "venv/bin/python"
CHECKOUT = ROOT / "benchmark"
CONFIG = Path(__file__).resolve().with_name("aisbench_runtime") / "perf_config.py"
# Hash LF-normalized sources of the two editable packages.
SOURCES = {
    "plugins/prefix_cache/ais_bench_prefix_cache": "235dc34462048e6817709ceb8d3c60e126f84dd7f4a1895b13a975c920a93508",
    "ais_bench/benchmark": "5cb65fe8b40f265d940cca5675c5e1731b05d305abfa015f377780578361b1e6",
}


def image_probe(corpus, *, optional):
    program = Path(__file__).read_text(encoding="utf-8")
    fallback = ' || echo "AISBench client unavailable, functional probes remain enabled" >&2' if optional else ""
    return (f"timeout -k 2 30 {PYTHON} -IB - check {corpus} <<'AISBENCH_CHECK'{fallback}\n"
            + program + "\nAISBENCH_CHECK\n")


def verify_installation():
    for name, expected in SOURCES.items():
        root = CHECKOUT / name
        digest = hashlib.sha256()
        for path in sorted(root.rglob("*.py")):
            sha = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest()
            digest.update(path.relative_to(CHECKOUT).as_posix().encode() + b"\0" + sha)
        if digest.hexdigest() != expected:
            raise ValueError("Unexpected AISBench source: " + name)
    import ais_bench
    import ais_bench_prefix_cache
    for module, path in ((ais_bench, "ais_bench"), (ais_bench_prefix_cache, "plugins/prefix_cache/ais_bench_prefix_cache")):
        if Path(module.__file__).resolve().parent != (CHECKOUT / path).resolve():
            raise ValueError("Install AISBench and its plugin from the pinned checkout in editable mode")
    return {key: version(key) for key in ("ais-bench-benchmark", "ais-bench-prefix-cache", "transformers", "tokenizers")}


def scenario(case, url, folder):
    spec = case["performance"]
    count = spec["num_request"]
    groups = {"count": count, "assignment": {"mode": "uniform"}}
    if spec.get("version") == 2:
        from perf_plan import corpus_selection
        groups["overrides"] = corpus_selection(spec)
    return {
        "run": {"run_id": "kvclient", "random_seed": spec["random_seed"], "output_dir": str(folder / "inputs")},
        "tokenizer": {"path": case["model_path"], "block_size": spec["block_size"], "trust_remote_code": False},
        "corpus": {"path": str(ROOT / "gsm8k.jsonl"), "field": "question"},
        "requests": {"count": count, "input_length": {"mode": "fixed", "value": spec["input_len"]},
                     "output_length": {"mode": "fixed", "value": spec["output_len"]}},
        # The same prepared formal requests are used for all three paths. Cold skips the seed plan.
        "prefix_cache": {"mode": "warmup", "target_hit_rate": spec["hit_rate"],
                         "groups": groups},
        "service": {"model": case["model"], "dp_size": 1, "inference_url": url + "/v1/completions",
                    "metrics_url": url + "/metrics", "timeout_seconds": 300},
        "aisbench": {"config": str(CONFIG), "work_dir": str(folder / "results"),
                     "extra_args": {"--num-warmups": 0}, "dataset": {"abbr": "kvclient"},
                     "model": {"abbr": "service", "attr": "service", "stream": True, "retry": 1,
                               "max_out_len": spec["output_len"], "batch_size": spec["concurrency"],
                               "generation_kwargs": {"temperature": 0, "ignore_eos": True}}},
    }


def prefix_pairs(manifest, rows, encode):
    """Re-tokenize the paired requests. Each group must own its first cache block."""
    seeds = {s["group_id"]: s for s in manifest["warmup"]["plan"]}
    block = manifest["tokenizer"]["block_size"]
    pairs, first_blocks = [], set()
    for row in rows:
        seed, prompt = seeds.pop(row["group_id"])["prompt"], row["question"]
        a, b = encode(seed), encode(prompt)
        cut = row["shared_prefix_tokens"]
        first = tuple(b[:block])
        if (len(a) != len(b) or len(b) != row["actual_input_tokens"] or first in first_blocks
                or a[:cut] != b[:cut] or a[cut:cut+block] == b[cut:cut+block]):
            raise ValueError("Wrong token prefix or non-independent cache blocks")
        first_blocks.add(first)
        pairs.append([hashlib.sha256(s.encode()).hexdigest() for s in (seed, prompt, str(first))])
    if seeds:
        raise ValueError("Unpaired prefix seed")
    return pairs


def run(action):
    versions = verify_installation()
    if action == "check":
        if hashlib.sha256((ROOT / "gsm8k.jsonl").read_bytes()).hexdigest() != sys.argv[2]:
            raise ValueError("Expected the pinned GSM8K test split")
        return
    from ais_bench_prefix_cache.artifacts import validate_artifacts
    from ais_bench_prefix_cache.pipeline import prepare_scenario
    from ais_bench_prefix_cache.runtime import VLLMClient, render_aisbench_config
    from ais_bench_prefix_cache.scenario import load_scenario, new_execution_timestamp, with_execution_timestamp

    folder = Path.cwd()
    path = folder / "scenario.json"
    if action == "prepare":
        from transformers import AutoTokenizer
        timestamp = new_execution_timestamp()
        tokenizer = AutoTokenizer.from_pretrained(json.loads(path.read_bytes())["tokenizer"]["path"],
                                                  trust_remote_code=False, local_files_only=True)
        prepare_scenario(path, tokenizer_loader=lambda _: tokenizer, execution_timestamp=timestamp)
        result = folder / ("inputs_" + timestamp) / "result"
        manifest, = result.glob("*.manifest.json")
        full, = result.glob("*.full.jsonl")
        with full.open("rb") as stream:
            pairs = prefix_pairs(json.loads(manifest.read_bytes()), map(json.loads, stream),
                                 lambda text: tokenizer.encode(text, add_special_tokens=False))
        (folder / "client.json").write_text(json.dumps(dict(timestamp=timestamp, versions=versions, pairs=pairs)))
        return
    receipt = json.loads((folder / "client.json").read_bytes())
    if versions != receipt["versions"]:
        raise ValueError("AISBench environment changed after prepare")
    config = with_execution_timestamp(load_scenario(path), receipt["timestamp"])
    manifest, = config.output_dir.glob("result/*.manifest.json")
    validate_artifacts(manifest)
    if action == "perf_seed":
        client = VLLMClient(config)
        for item in json.loads(manifest.read_bytes())["warmup"]["plan"]:
            response = client.send_completion(item["prompt"], 1)
            if (not response.get("choices") or response["usage"]["prompt_tokens"] != item["input_tokens"]
                    or response["usage"]["completion_tokens"] != 1):
                raise ValueError("Incomplete prefix seed or incompatible server tokenizer")
        return
    if action != "perf_measure":
        raise ValueError("Unknown performance action")
    # run_scenario would reset and warm the model, invalidating the external-read window.
    sys.path.insert(0, str(CONFIG.parent))
    generated = render_aisbench_config(CONFIG, config)
    os.environ["PYTHONPATH"] = str(CONFIG.parent)
    os.environ["AISBENCH_PREFIX_CACHE_MANIFEST"] = str(manifest)
    os.environ["AISBENCH_PREFIX_CACHE_SCENARIO"] = str(path)
    os.execv(sys.executable, [sys.executable, "-sBm", "ais_bench.benchmark.cli.main",
                             str(generated), "--mode", "perf", "--num-warmups", "0"])


if __name__ == "__main__":
    run(sys.argv[1])
