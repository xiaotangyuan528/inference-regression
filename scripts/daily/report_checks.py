"""Validate per-action and per-question evidence identically during finalization and audit."""
from criteria import valid_report
import cache_evidence
from evidence import document
import reference_data
from scenarios import invocations, REPORTS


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
            or actual["observations"].get("checks") != report["checks"]):
        raise ValueError("Invalid question, answer or cache observations")
    if node.action in ("write", "readback"):
        if profile.get("weight_format") or profile.get("transfer_mode") == "direct_prefetch":
            events = actual["io"].get("callbacks")
            if cache_evidence.callback_error(profile, node.action, events):
                raise ValueError("Archived transfer callbacks do not prove completion")
            if cache_evidence.contract(profile).collector == "ranges":
                span = actual["io"].get("engine_log_span")
                log = output / (node.engine_log + ".log")
                if (not isinstance(span, list) or len(span) != 2 or any(type(x) is not int for x in span)
                        or not 0 <= span[0] < span[1] <= log.stat().st_size):
                    raise ValueError("Invalid Mooncake engine log span")
                with log.open("rb") as stream:
                    stream.seek(span[0])
                    raw = stream.read(span[1] - span[0]).decode("utf-8", errors="replace")
                if events != cache_evidence.range_events(raw):
                    raise ValueError("Mooncake results differ from the archived engine log")
            metrics = actual["observations"].get("metrics", {})
            for key in cache_evidence.contract(profile).metrics(node.action).values():
                if type(metrics.get(key)) not in (int, float) or not metrics[key] > 0:
                    raise ValueError("Archived external cache counters do not prove a hit")
        objects = actual["io"]["objects"]
        if (not isinstance(objects, list) or not objects
                or any(not isinstance(k, str) or not k for k in objects)
                or len(set(objects)) != len(objects)):
            raise ValueError("Missing or invalid cache objects")
    if node.action == "readback":
        if (not set(objects) <= set(document(writer / "io.json")["objects"])
                or actual["request"] != document(writer / "request.json")):
            raise ValueError("Readback does not match the recorded write")
    return actual


def verify_assertions(output, name, profile):
    prompt = profile.get("prompt", {})
    for node in invocations(profile):
        if node.action not in REPORTS:
            continue
        root = output / node.step
        report = document(root / "test-report.json")
        if not valid_report(report, name, node.step, profile):
            raise ValueError(f"Invalid {node.step} assertions")
        if node.action == "verify":
            continue
        if "questions" not in prompt:
            # Historic single-question reports only retained the check totals.
            if "stepId" in report or profile.get("weight_format"):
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
