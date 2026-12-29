"""Measure a single workflow window on this run's managed vLLM endpoint."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener

from case_probe import cache_files, write_json
import cache_evidence as evidence
import perf_client as client
from perf_evidence import (FailedCheck, OPTIONAL, QUERIES, SUCCESS, TRACKED, prepared, report_for, require)
import plans
from perf_plan import combined, directory, window
from scenarios import invocation


def engine_id(session):
    pid = int((session / "engine.pid").read_text().strip())
    proc = Path("/proc") / str(pid)
    tag = ("RUN_ID=" + os.environ["RUN_ID"]).encode()
    require(pid > 0 and tag in (proc / "environ").read_bytes().split(b"\0"), "unowned engine")
    # Field 22 is the start time in ticks. The process name can itself contain ')'.
    ticks = (proc / "stat").read_text().rsplit(")", 1)[1].split()[19]
    return f"{pid}:{ticks}"


def invoke(folder, action):
    env = dict(PATH=f"{client.PYTHON.parent}:/usr/local/bin:/usr/bin:/bin", HOME=str(folder),
               LANG="C.UTF-8", TRANSFORMERS_OFFLINE="1", HF_HUB_OFFLINE="1",
               NO_PROXY="127.0.0.1,localhost", TOKENIZERS_PARALLELISM="false", OMP_NUM_THREADS="2")
    if os.getenv("LD_LIBRARY_PATH"):
        env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]
    log = folder / (action + ".log")
    with log.open("xb") as stream:
        result = subprocess.run([str(client.PYTHON), "-IB", client.__file__, action], cwd=folder, env=env,
                                stdout=stream, stderr=subprocess.STDOUT)
    require(result.returncode == 0, f"{action} failed, see {log}")


def measure(session, profile, step, url):
    node = invocation(profile, step)
    require(re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}", url), "expected managed localhost service")
    spec, seed = window(profile, step)
    folder, out, cache = directory(session, spec), session / step, session / "cache"
    out.mkdir()
    pending = session / (node.engine_log + ".pending")
    require(not pending.exists(), "an earlier request did not finish on this engine")
    cfg = client.scenario(dict(profile, performance=spec), url, folder)
    if node.action == "perf_seed" or not seed:
        folder.mkdir(parents=True)
        write_json(folder / "scenario.json", cfg)
        invoke(folder, "prepare")
    else:
        require(plans.read(folder / "scenario.json") == cfg, "configuration changed after seeding")
    prepared(folder, spec)
    opener = build_opener(ProxyHandler({}))

    def snapshot(label):
        with opener.open(url + "/metrics", timeout=10) as response:
            raw = response.read().decode("utf-8")
        files = cache_files(cache)
        (out / f"metrics-{label}.txt").write_text(raw, encoding="utf-8")
        write_json(out / f"files-{label}.json", files)
        return evidence.counters(raw, TRACKED + OPTIONAL), files

    start = engine_id(session)
    before, files = snapshot("before")
    if node.action == "perf_measure" and seed:
        previous = session / seed
        report = plans.read(previous / "test-report.json")
        require(report == report_for(session, profile, seed), "invalid prefix seed")
        require((report["measurement"]["cache"]["engine"] == start) == (spec["cache"] == "hbm"),
                "unexpected engine lifecycle")
        seed_files = json.loads((previous / "files-after.json").read_bytes())
        evidence.require_written_objects(set(seed_files), files)
    elif not combined(spec):
        require(not files, "cache already populated before cold requests")
    offsets = evidence.log_offsets(session, node.engine_log)
    watch = evidence.FileReads(cache, set(files))
    try:
        # Leave the marker on timeout or lost client. Only an owned restart changes the engine log.
        pending.touch(exist_ok=False)
        invoke(folder, node.action)
        pending.unlink()
        # vLLM may flush stats on a later tick. Poll only metrics, never replay requests.
        deadline = time.monotonic() + 60
        last = None
        while True:
            after, visible = snapshot("after")
            diff = evidence.difference(before, after)
            stamp = (diff, visible)
            if (diff.get(SUCCESS, 0) >= spec["num_request"]
                    and diff.get(QUERIES, 0) >= spec["num_request"] * spec["input_len"]
                    and visible and stamp == last) or time.monotonic() >= deadline:
                break
            last = stamp
            time.sleep(1)
        obs = dict(engineBefore=start, engineAfter=engine_id(session), readObjects=watch.collect())
        if combined(spec):
            _, _, obs["logs"] = evidence.log_window(session, node.engine_log, offsets)
        write_json(out / "observations.json", obs)
    finally:
        watch.close()
    try:
        report = report_for(session, profile, step)
    except FailedCheck as error:
        write_json(out / "test-report.json", dict(case_id=profile["id"], stepId=step, checked=1, failed=1,
                                                   passed=0, checks={"measurement": False}, error=str(error)))
        print(error, file=sys.stderr)
        sys.exit(1)
    write_json(out / "test-report.json", report)
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    try:
        measure(Path(os.environ["RUN_OUTPUT"]), plans.read(Path(os.environ["UCM_CASE_PROFILE"])),
                sys.argv[1], os.environ["UCM_SERVICE_URL"])
    except (ValueError, KeyError, TypeError, OSError, IndexError) as exc:
        print(f"AISBench measurement incomplete: {exc}", file=sys.stderr)
        sys.exit(2)
