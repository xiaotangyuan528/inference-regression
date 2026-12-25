"""Execute the configured daily cache assertions, one workflow step at a time."""
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

import cache_evidence as evidence
from criteria import valid_report
from scenarios import invocation
import reference_data
from reference_data import answer_matches
from cache_evidence import LAYERWISE_CONNECTOR, READ, WRITE, ERRORS


class Incomplete(Exception):
    pass


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def make_payload(profile):
    return reference_data.payload(profile, profile["prompt"])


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


def evaluate_minimums(minimums, deltas, checks, missing, mapping=None):
    for name, minimum in minimums.items():
        counter = (mapping or {}).get(name, name)
        if counter not in deltas:
            missing.append(name)
        else:
            checks["minimum:" + name] = deltas[counter] >= minimum


def cache_files(cache):
    return sorted(str(p.relative_to(cache)) for p in cache.rglob("*.bin") if p.is_file() and p.stat().st_size)


def evaluate(phase, answer, choices, deltas, files_before, files_after, logs, cache):
    # Compatibility for the standalone native-connector diagnostic.
    objects = set(files_after) - set(files_before)
    checks, unavailable = evidence.native(phase, deltas, logs, objects, cache)
    checks["answer_correct"] = answer_matches(answer, choices)
    return checks, unavailable


def read_json(directory, key):
    return json.loads((directory / (key + ".json")).read_bytes())


def finish(profile, node, out, checks, *, sample=None, ids=None):
    passed = sum(checks.values())
    report = {
        "case_id": profile["id"], "checked": len(checks), "passed": passed,
        "failed": len(checks) - passed, "checks": checks, "stepId": node.step,
    }
    if node.action == "readback":
        report["writeStep"] = node.writer
    if ids is not None:
        report["sampleIds"] = ids
    if sample is not None:
        report["sampleId"] = sample
    if not report["failed"] and not valid_report(report, profile["id"], node.step, profile):
        raise Incomplete("Case report is missing mandatory evidence")
    write_json(out / "test-report.json", report)
    print(json.dumps(report), flush=True)
    return report


def probe(profile, node, out, cache, session, request):
    phase = node.action
    prompt = profile["prompt"]
    minimums = profile.get("minimum_deltas", {}).get(phase, {})
    mapping = evidence.contract(profile).metrics(phase) if phase != "request" else {}
    tracked = set(mapping.values()) | {mapping.get(k, k) for k in minimums}

    def snapshot(label):
        raw = request("/metrics")
        (out / f"metrics-{label}.txt").write_text(raw, encoding="utf-8")
        files = cache_files(cache)
        write_json(out / f"files-{label}.json", files)
        return counters(raw, tracked), files

    request("/health")
    payload = reference_data.payload(profile, prompt, node.step if phase == "request" else node.writer)
    if phase == "readback":
        directory = session / node.writer
        if "id" in prompt:
            directory = directory / "questions" / prompt["id"]
        written = read_json(directory, "test-report")
        if not valid_report(written, profile["id"], node.writer, profile):
            raise Incomplete("No successful write for this case")
        if read_json(directory, "request") != payload:
            raise Incomplete("Replay payload differs from the write request")
    write_json(out / "request.json", payload)
    if phase == "request":
        reply = json.loads(request("/v1/chat/completions", payload))
        write_json(out / "response-1.json", reply)
        checks = {"answer_correct": reference_data.score(reply, prompt)}
        write_json(out / "io.json", {})
        write_json(out / "observations.json", {"checks": checks})
        return finish(profile, node, out, checks, sample=prompt.get("id"))
    before, files_before = snapshot("before")
    native_ranges = evidence.contract(profile).collector == "ranges"
    events = session / (node.engine_log + ".log" if native_ranges else "callbacks.log")
    offset = events.stat().st_size if events.exists() else 0
    keys = set()
    if phase == "readback":
        keys = set(json.loads((directory / "files-after.json").read_text()))
        keys -= set(json.loads((directory / "files-before.json").read_text()))
        if not keys or not keys.issubset(files_before):
            raise Incomplete("Cold write objects missing before readback")
    watch = evidence.FileReads(cache, keys)
    try:
        reply = json.loads(request("/v1/chat/completions", payload))
        # Preserve the engine response even when the separate IO evidence is incomplete.
        write_json(out / "response-1.json", reply)
        accessed = watch.collect()
    finally:
        watch.close()
    correct = reference_data.score(reply, prompt)
    deadline = time.monotonic() + 60
    while True:
        after, files_after = snapshot("after")
        deltas = difference(before, after)
        log_name = node.engine_log
        log_files = [session / f"{log_name}.log", *sorted((session / f"{log_name}-ucm").rglob("*.log*"))]
        logs = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in log_files if p.is_file())
        objects = sorted(set(files_after) - set(files_before)) if phase == "write" else accessed
        callbacks, io = [], {"objects": objects}
        if events.exists():
            with events.open("rb") as stream:
                stream.seek(offset)
                raw = stream.read()
                if native_ranges:
                    io["engine_log_span"] = [offset, stream.tell()]
                    callbacks = evidence.range_events(raw.decode("utf-8", errors="replace"))
                else:
                    callbacks = raw.decode("ascii").splitlines()
        checks, unavailable = evidence.assess(profile, phase, deltas, logs, callbacks, objects, cache)
        checks["answer_correct"] = correct
        evaluate_minimums(minimums, deltas, checks, unavailable, mapping)
        write_json(out / "io.json", dict(io, callbacks=callbacks))
        if (not checks["answer_correct"] or not checks["no_cache_errors"]
                or (all(checks.values()) and not unavailable) or time.monotonic() >= deadline):
            break
        time.sleep(2)
    write_json(out / "observations.json", {"metrics": deltas, "missing_evidence": unavailable, "checks": checks})
    if unavailable and checks["answer_correct"] and checks["no_cache_errors"]:
        raise Incomplete("Missing evidence: " + ", ".join(unavailable))
    return finish(profile, node, out, checks, sample=prompt.get("id"))


def run(profile, out, cache, session, url):
    node = invocation(profile, out.name)
    if node.action not in {"write", "readback", "request"}:
        raise Incomplete(f"Unknown case phase: {out.name}")
    opener = build_opener(ProxyHandler({}))

    def request(path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = Request(url + path, data, {"Content-Type": "application/json"})
        with opener.open(req, timeout=180 if data else 10) as response:
            return response.read().decode()

    prompt = reference_data.validate(profile["prompt"])
    if node.action == "readback":
        producer = read_json(session / node.writer, "test-report")
        if not valid_report(producer, profile["id"], node.writer, profile):
            raise Incomplete("No successful write for this case")
    if "questions" not in prompt:
        report = probe(profile, node, out, cache, session, request)
    else:
        reports = {}
        details = {key: {} for key in ("request", "response-1", "observations", "io")}
        for row in reference_data.questions(prompt):
            key = row["id"]
            directory = out / "questions" / key
            directory.mkdir(parents=True, exist_ok=True)
            reports[key] = probe(dict(profile, prompt=row), node, directory, cache, session, request)
            for item, records in details.items():
                records[key] = read_json(directory, item)
        for item, records in details.items():
            write_json(out / (item + ".json"), {"questions": records})
        names = set().union(*(r["checks"] for r in reports.values()))
        checks = {key: all(r["checks"].get(key) is True for r in reports.values()) for key in sorted(names)}
        report = finish(profile, node, out, checks, ids=list(reports))
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    try:
        profile = json.loads(Path(os.environ["UCM_CASE_PROFILE"]).read_text(encoding="utf-8"))
        output = Path(os.environ["RUN_OUTPUT"])
        raise SystemExit(run(
            profile, output, Path(os.environ["UCM_FAKE_CACHE_DIR"]), output.parent, os.environ["UCM_SERVICE_URL"]
        ))
    except (Incomplete, OSError, ValueError, KeyError, IndexError, TypeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2) from error
