"""Execute the configured daily cache assertions, one workflow step at a time."""
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

import cache_evidence as evidence
from criteria import native_layerwise, valid_report

WRITE = ("ucm:save_bytes_total", "ucm:connector_save_kv_layer_duration_ms_count")
READ = (
    "ucm:ucm_hit_tokens_total",
    "ucm:load_bytes_total",
    "ucm:connector_wait_for_layer_load_duration_ms_count",
)
ERRORS = (
    "ucm:connector_dump_submit_errors_total",
    "ucm:connector_dump_wait_errors_total",
    "ucm:connector_lookup_errors_total",
    "ucm:connector_load_submit_errors_total",
    "ucm:connector_load_wait_errors_total",
    "ucm:connector_load_invalid_requests_total",
)
NATIVE_ERROR = re.compile(r"ASU .* failed:|Failed to (?:init|shutdown) ASU client:", re.I)
LAYERWISE_CONNECTOR = re.compile(
    r"Init UCM(?:HybridLinearAttention)?LayerWiseConnector\b|"
    r"\bUCMHybridLinearAttentionLayerWiseConnector initialized\b"
)


class Incomplete(Exception):
    pass


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def answer_matches(content, choices):
    def normalize(value):
        return " ".join(unicodedata.normalize("NFKC", value).casefold().split()).rstrip(".。!")
    return isinstance(content, str) and normalize(content) in {normalize(x) for x in choices}


def make_payload(profile):
    prompt = profile["prompt"]
    lines = [
        prompt["context_line"].format(number=i + 1)
        for i in range(prompt["context_lines"])
    ]
    return {
        "model": profile["model"],
        "messages": [{"role": "user", "content": "\n".join(lines + [prompt["fact"], prompt["question"]])}],
        "temperature": 0,
        "max_tokens": profile["max_answer_tokens"],
        "stream": False,
    }


def counters(raw, extra=()):
    result = {}
    accepted = (*WRITE, *READ, *ERRORS, *evidence.METRICS, *extra)
    for line in raw.splitlines():
        match = re.fullmatch(r"([\w:]+)(\{.*\})?\s+(\S+)(?:\s+\d+)?", line)
        if match and match[1] in accepted:
            value = float(match[3])
            if not 0 <= value < float("inf"):
                raise Incomplete(f"Invalid metric for {match[1]}")
            result[match[1] + (match[2] or "")] = value
    return result


def difference(before, after):
    if any(key not in after or after[key] < value for key, value in before.items()):
        raise Incomplete("Counter disappeared or reset during the request")
    deltas = {}
    for key, value in after.items():
        name = key.split("{", 1)[0]
        deltas[name] = deltas.get(name, 0) + value - before.get(key, 0)
    return deltas


def evaluate_minimums(minimums, deltas, checks, missing):
    for name, minimum in minimums.items():
        if name not in deltas:
            missing.append(name)
        else:
            checks["minimum:" + name] = deltas[name] >= minimum


def cache_files(cache):
    return sorted(str(p.relative_to(cache)) for p in cache.rglob("*.bin") if p.is_file() and p.stat().st_size)


def evaluate(phase, answer, choices, deltas, files_before, files_after, logs, cache):
    checks = {"answer_correct": answer_matches(answer, choices)}
    names = WRITE if phase == "write" else READ
    matches = bool(LAYERWISE_CONNECTOR.search(logs))
    backend = bool(re.search(r"AsuStore::TransProviderBackend to fake\b", logs, re.I))
    path = f"AsuStore::FakeBackendPath to {cache}." in logs
    checks["no_cache_errors"] = not NATIVE_ERROR.search(logs) and all(
        deltas.get(name, 0) == 0 for name in ERRORS
    )
    unavailable = [name for name in names if name not in deltas]
    if not (matches and backend and path):
        unavailable.append("layerwise connector and native ASU FAKE backend logs")
    if phase == "write":
        checks.update(
            kvclient_write_observed=deltas.get(WRITE[0], 0) > 0 and bool(set(files_after) - set(files_before)),
            layerwise_write_observed=deltas.get(WRITE[1], 0) > 0,
        )
    else:
        checks.update(
            external_hit=deltas.get(READ[0], 0) > 0,
            kvclient_load_observed=deltas.get(READ[1], 0) > 0,
            layerwise_wait_completed=deltas.get(READ[2], 0) > 0,
        )
    return checks, unavailable


def run(profile, out, cache, session, url):
    from scenarios import engine_logs, report_phases
    phase = out.name
    if phase not in {"write", "readback"} or phase not in report_phases(profile):
        raise Incomplete(f"Unknown case phase: {phase}")
    minimums = profile.get("minimum_deltas", {}).get(phase, {})
    opener = build_opener(ProxyHandler({}))

    def request(path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = Request(url + path, data, {"Content-Type": "application/json"})
        with opener.open(req, timeout=180 if data else 10) as response:
            return response.read().decode()

    def snapshot(label):
        raw = request("/metrics")
        (out / f"metrics-{label}.txt").write_text(raw, encoding="utf-8")
        files = cache_files(cache)
        write_json(out / f"files-{label}.json", files)
        return counters(raw, minimums), files

    request("/health")
    payload = make_payload(profile)
    if phase == "readback":
        written = json.loads((session / "write/test-report.json").read_text(encoding="utf-8"))
        if written["failed"] or written.get("case_id") != profile["id"]:
            raise Incomplete("No successful write for this case")
        stored = json.loads((session / "write/request.json").read_text(encoding="utf-8"))
        if stored != payload:
            raise Incomplete("Replay payload differs from the write request")
        payload = stored
    write_json(out / "request.json", payload)
    before, files_before = snapshot("before")
    extended = not native_layerwise(profile)
    events = session / "callbacks.log"
    offset = events.stat().st_size if events.exists() else 0
    keys = set()
    if phase == "readback":
        directory = session / "write"
        keys = set(json.loads((directory / "files-after.json").read_text()))
        keys -= set(json.loads((directory / "files-before.json").read_text()))
        if not keys or not keys.issubset(files_before):
            raise Incomplete("Cold write objects missing before readback")
    watch = evidence.FileReads(cache, keys)
    try:
        reply = json.loads(request("/v1/chat/completions", payload))
        accessed = watch.collect()
    finally:
        watch.close()
    write_json(out / "response-1.json", reply)
    choice = reply["choices"][0]
    if choice.get("finish_reason") == "length":
        raise Incomplete("Model reached the response token limit")
    answer = choice["message"].get("content")
    if isinstance(answer, str) and "</think>" in answer:
        answer = answer.rsplit("</think>", 1)[1].strip()
    deadline = time.monotonic() + 60
    while True:
        after, files_after = snapshot("after")
        deltas = difference(before, after)
        log_name = engine_logs(profile)[0 if phase == "write" else -1]
        log_files = [session / f"{log_name}.log", *sorted((session / f"{log_name}-ucm").rglob("*.log*"))]
        logs = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in log_files if p.is_file())
        objects = sorted(set(files_after) - set(files_before)) if phase == "write" else accessed
        callbacks = []
        if extended:
            if events.exists():
                with events.open("rb") as stream:
                    stream.seek(offset)
                    callbacks = stream.read().decode("ascii").splitlines()
            checks, unavailable = evidence.assess(profile, phase, deltas, logs, callbacks, objects, cache)
            checks["answer_correct"] = answer_matches(answer, profile["prompt"]["accepted_answers"])
            checks["no_cache_errors"] &= not NATIVE_ERROR.search(logs) and not any(
                deltas.get(name, 0) for name in ERRORS
            )
        else:
            checks, unavailable = evaluate(
                phase, answer, profile["prompt"]["accepted_answers"], deltas, files_before, files_after, logs, cache
            )
            if phase == "readback":
                checks["written_objects_read"] = bool(accessed)
        if extended:
            checks["connector_evidence"] = not unavailable
        evaluate_minimums(minimums, deltas, checks, unavailable)
        write_json(out / "io.json", {"objects": objects, "callbacks": callbacks})
        if (not checks["answer_correct"] or not checks["no_cache_errors"]
                or (all(checks.values()) and not unavailable) or time.monotonic() >= deadline):
            break
        time.sleep(2)
    write_json(out / "observations.json", {"metrics": deltas, "missing_evidence": unavailable, "checks": checks})
    if unavailable and checks["answer_correct"] and checks["no_cache_errors"]:
        raise Incomplete("Missing evidence: " + ", ".join(unavailable))
    passed = sum(checks.values())
    report = {
        "case_id": profile["id"], "checked": len(checks), "passed": passed,
        "failed": len(checks) - passed, "checks": checks,
    }
    if not report["failed"] and not valid_report(report, profile["id"], phase, profile):
        raise Incomplete("Case report is missing mandatory evidence")
    write_json(out / "test-report.json", report)
    print(json.dumps(report), flush=True)
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    try:
        profile = json.loads(Path(os.environ["UCM_CASE_PROFILE"]).read_text(encoding="utf-8"))
        output = Path(os.environ["RUN_OUTPUT"])
        raise SystemExit(run(
            profile, output, Path(os.environ["UCM_FAKE_CACHE_DIR"]), output.parent, os.environ["UCM_SERVICE_URL"]
        ))
    except (Incomplete, OSError, ValueError, KeyError, IndexError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2) from error
