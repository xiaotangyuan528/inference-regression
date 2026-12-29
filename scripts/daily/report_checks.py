"""Validate per-action and per-question evidence identically during finalization and audit."""
import json
import re

from criteria import valid_report
import cache_evidence
from plans import read as document
import reference_data
from scenarios import invocations, REPORTS, combined


def resolved_profile(session, frozen, actual, resources=None):
    """Bind only the verified TP to a copy. A dynamic case has no TP in its frozen plan."""
    if frozen.get("report_version") != 2:
        return dict(frozen, tensor_parallel_size=actual["tensor_parallel_size"]) if "tensor_parallel_size" in actual else frozen
    devices = session / "physical-npus.txt"
    if devices.is_symlink() or devices.stat().st_size > 4096:
        raise ValueError("Invalid physical NPU evidence")
    cards = devices.read_text().strip().split(",")
    tp = actual.get("tensor_parallel_size")
    dp = actual.get("data_parallel_size", 1)
    logical = [str(i) for i in range(len(cards))]
    if (any(not re.fullmatch(r"0|[1-9][0-9]*", d) for d in cards) or len(set(cards)) != len(cards)
            or type(tp) is not int or tp < 1 or type(dp) is not int or dp < 1 or tp * dp != len(cards)
            or type(actual.get("npu_count")) is not int or actual["npu_count"] != len(cards)
            or actual.get("visible_devices") != logical or actual.get("npu_selection") != "explicit"
            or frozen.get("data_parallel_size", 1) != dp
            or any(type(frozen[k]) is not int or frozen[k] != actual.get(k)
                   for k in ("npu_count", "tensor_parallel_size", "data_parallel_size") if k in frozen)):
        raise ValueError("Runtime TP / DP differs from the plan or physical allocation")
    if resources is not None:
        if (type(resources.get("tpSize")) is not int or resources["tpSize"] != tp
                or type(resources.get("dpSize", 1)) is not int or resources.get("dpSize", 1) != dp
                or not isinstance(resources.get("cardModels"), dict) or set(resources["cardModels"]) != set(cards)):
            raise ValueError("Host TP / DP or devices differ from the runtime")
    return dict(frozen, tensor_parallel_size=tp)


def verify_snapshots(directory, profile, phase, observations, written):
    """Replay the two snapshots saved by the v2 probe, including per-rank counter resets."""
    mapping, minimums, tracked = cache_evidence.tracked_metrics(profile, phase)
    metrics = observations.get("metrics")
    if (observations.get("missing_evidence") != [] or not isinstance(metrics, dict)
            or any(type(x) not in (int, float) or not 0 <= x < float("inf") for x in metrics.values())):
        raise ValueError("Incomplete or invalid archived metrics")
    counts, files = [], []
    for label in ("before", "after"):
        raw = (directory / f"metrics-{label}.txt").read_text(encoding="utf-8")
        counts.append(cache_evidence.counters(raw, tracked))
        keys = json.loads((directory / f"files-{label}.json").read_bytes())
        if (not isinstance(keys, list) or any(not isinstance(k, str) or not k for k in keys)
                or len(keys) != len(set(keys))):
            raise ValueError("Invalid cache file snapshot")
        files.append(set(keys))
    deltas = cache_evidence.difference(*counts)
    checks, missing = {}, []
    cache_evidence.evaluate_minimums(minimums, deltas, checks, missing, mapping)
    if (metrics != deltas or not cache_evidence.clean(deltas, "") or missing or not all(checks.values())
            or any(deltas.get(name, 0) <= 0 for name in mapping.values())):
        raise ValueError("Archived counters do not prove the required cache activity")
    if phase == "readback":
        cache_evidence.require_written_objects(written, files[0])
    elif written != files[1] - files[0]:
        raise ValueError("Cache objects differ from the request snapshots")


def verify_callbacks(output, profile, node, io):
    events = io.get("callbacks")
    if cache_evidence.callback_error(profile, node.action, events):
        raise ValueError("Archived transfer callbacks do not prove completion")
    if cache_evidence.contract(profile).collector != "ranges":
        return
    span = io.get("engine_log_span")
    log = output / (node.engine_log + ".log")
    if (not isinstance(span, list) or len(span) != 2 or any(type(x) is not int for x in span)
            or not 0 <= span[0] < span[1] <= log.stat().st_size):
        raise ValueError("Invalid Mooncake engine log span")
    with log.open("rb") as stream:
        stream.seek(span[0])
        raw = stream.read(span[1] - span[0]).decode("utf-8", errors="replace")
    if events != cache_evidence.range_events(raw):
        raise ValueError("Mooncake results differ from the archived engine log")


def verify_sample(output, profile, node, question, directory, report):
    """Re-score each response and bind its IO to the exact producing request."""
    writer = output / node.writer
    if "id" in question:
        writer = writer / "questions" / question["id"]
    scope = node.step if node.action == "request" else node.writer
    actual = {k: document(directory / (k + ".json")) for k in ("request", "response-1", "io", "observations")}
    if (actual["request"] != reference_data.payload(profile, question, scope)
            or not reference_data.score(actual["response-1"], question)
            or actual["observations"].get("missing_evidence")
            or actual["observations"].get("checks") != report["checks"]
            or not all(v is True for v in actual["observations"]["checks"].values())):
        raise ValueError("Invalid question, answer or cache observations")
    if node.action in ("write", "readback"):
        objects = actual["io"]["objects"]
        if (not isinstance(objects, list) or not objects
                or any(not isinstance(k, str) or not k for k in objects)
                or len(set(objects)) != len(objects)):
            raise ValueError("Missing or invalid cache objects")
        written = set(objects)
        if node.action == "readback":
            written = set(document(writer / "io.json")["objects"])
            if not set(objects) <= written or actual["request"] != document(writer / "request.json"):
                raise ValueError("Readback does not match the recorded write")
        if profile.get("report_version") == 2:
            verify_callbacks(output, profile, node, actual["io"])
            if combined(profile.get("performance", {})):
                cache_evidence.check_window(output, node.engine_log, actual["io"]["logs"])
            verify_snapshots(directory, profile, node.action, actual["observations"], written)
    return actual


def verify_assertions(output, name, profile):
    spec = profile.get("performance")
    if spec is None or (combined(spec) and spec["functional"]):
        verify_functional(output, name, profile)
    if spec is not None:
        import perf_evidence
        if name != profile["id"]:
            raise ValueError("Performance case mismatch")
        return perf_evidence.verify(output, profile)


def verify_functional(output, name, profile):
    version = profile.get("report_version", 1)
    if type(version) is not int or version not in (1, 2):
        raise ValueError("Unknown case report version")
    prompt = profile.get("prompt", {})
    for node in invocations(profile):
        if node.action not in REPORTS or node.action in ("perf_seed", "perf_measure"):
            continue
        root = output / node.step
        report = document(root / "test-report.json")
        if not valid_report(report, name, node.step, profile):
            raise ValueError(f"Invalid {node.step} assertions")
        if node.action == "verify":
            continue
        if "questions" not in prompt:
            # Historic single-question reports only retained the check totals.
            if version == 2 or "stepId" in report:
                verify_sample(output, profile, node, prompt, root, report)
            continue
        collected = {k: {} for k in ("request", "response-1", "io", "observations")}
        for question in reference_data.questions(prompt):
            key = question["id"]
            folder = root / "questions" / key
            sample = document(folder / "test-report.json")
            if (not valid_report(sample, name, node.step, dict(profile, prompt=question))
                    or sample["checks"] != report["checks"]):
                raise ValueError(f"Invalid {node.step} sample {key}")
            actual = verify_sample(output, profile, node, question, folder, sample)
            for item in collected:
                collected[item][key] = actual[item]
        for item, values in collected.items():
            if document(root / (item + ".json")) != {"questions": values}:
                raise ValueError("Changed multi-question evidence")


def components(output, name, profile, steps):
    """Recheck every completed component, even when another component failed."""
    from perf_plan import windows
    from perf_evidence import verify_window

    def outcome(*keys):
        states = [steps[key]["state"] for key in keys]
        for state in ("incomplete", "failed", "skipped"):
            if state in states:
                return state
        if any(state != "succeeded" for state in states):
            raise ValueError("Unfinished measurement")
        return "passed"

    status, measurements = {}, {}
    if profile["performance"]["functional"]:
        status["functional"] = outcome("write", "readback")
        if status["functional"] == "passed":
            verify_functional(output, name, profile)
    for spec, seed, measure in windows(profile):
        key = spec["cache"]
        status[key] = outcome(seed, measure)
        if status[key] == "passed":
            measurements[key] = verify_window(output, profile, seed, measure)
    return status, measurements
