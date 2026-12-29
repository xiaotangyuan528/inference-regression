"""Cross-check successful workflow runs against the controller's durable evidence."""
import json
from pathlib import Path
import re
from scheduler_evidence import service_context


def document(path):
    obj = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj, dict):
        raise ValueError(f"Invalid evidence object: {path.name}")
    return obj


def valid_session_name(name, mode):
    prefix = {"dsh": "daily-dsh", "script": "daily"}.get(mode)
    return prefix is not None and bool(re.fullmatch(prefix + r"\.[A-Za-z0-9]{8}", name))


def verify_decisions(run, workflow=None, *, mode="dsh"):
    """Validate shared evidence, then the selected controller's own action format."""
    if mode not in ("dsh", "script"):
        raise ValueError("Unknown workflow mode")
    expected = workflow or json.loads((Path(__file__).resolve().parents[2] / "workflows/daily-wheel.json").read_text())
    steps = [s["id"] for s in expected]
    manifest = document(run / "manifest.json")
    result = document(run / "result.json")
    if (manifest["mode"] != mode or manifest["runId"] != run.name or result["runId"] != run.name
            or result["status"] != "passed" or result["exitCode"] != 0 or result["violations"]
            or result["interrupted"] or result["orchestratorError"] or result["cleanup"]["status"] != "clean"
            or set(result["steps"]) != set(steps)):
        raise ValueError(f"Inconsistent {mode} result")
    if not isinstance(manifest["workflow"], list) or len(manifest["workflow"]) != len(steps):
        raise ValueError("Unexpected workflow length")
    for spec, entry in zip(expected, manifest["workflow"]):
        if not isinstance(entry, dict) or any(entry.get(k) != v for k, v in spec.items()):
            raise ValueError("Unexpected candidate workflow")
        step = spec["id"]
        actual = document(run / (step + ".json"))
        if actual != result["steps"][step] or actual["state"] != "succeeded" or actual["exitCode"] != 0:
            raise ValueError(f"Inconsistent task evidence for {step}")

    count = len(list(run.glob("decision-*.json")))
    if mode == "script":
        # The deterministic controller writes JSON actions only. It cannot tail logs or skip a step.
        actions = [{"action": "run", "step": step} for step in steps] + [{"action": "finish"}]
        if (manifest["config"].get("adapter") != "process" or count != len(actions)
                or any(run.glob("decision-*.log"))
                or any(document(run / f"decision-{i}.json") != action for i, action in enumerate(actions))):
            raise ValueError("Invalid script workflow history")
        return count
    if not len(steps) < count <= manifest["config"]["dsh"]["maxDecisions"]:
        raise ValueError("Missing or excessive DSH decisions")
    executed = []
    for number in range(count):
        base = run / f"decision-{number}"
        decision = document(base.with_suffix(".json"))
        log = base.with_suffix(".log")
        if not 0 < log.stat().st_size <= 65536:
            raise ValueError("Missing or oversized DSH decision log")
        action = decision["action"]
        if number == count - 1:
            if action != "finish" or executed != steps:
                raise ValueError("Missing DSH finish or incomplete workflow")
        elif action == "run" and len(executed) < len(steps) and decision["step"] == steps[len(executed)]:
            executed.append(decision["step"])
        elif action != "tail" or decision["step"] not in executed:
            raise ValueError("Out-of-order DSH decision")
    return count


def partial_script(run, workflow, code):
    """Failed Script runs omit finish and auto-skip blocked nodes without a decision."""
    manifest = document(run / "manifest.json")
    result = document(run / "result.json")
    steps = result["steps"]
    if (code not in (1, 2) or result["exitCode"] != code or result["status"] != ("failed" if code == 1 else "incomplete")
            or result["runId"] != run.name or manifest["runId"] != run.name or manifest["mode"] != "script"
            or manifest["config"].get("adapter") != "process" or manifest["workflow"] != workflow
            or result["violations"] or result["interrupted"] or result["orchestratorError"]
            or result["cleanup"]["status"] != "clean" or set(steps) != {s["id"] for s in workflow}
            or any(run.glob("decision-*.log"))):
        raise ValueError("Invalid partial Script history")
    count = 0
    failures = set()
    for spec in workflow:
        key = spec["id"]
        actual = document(run / (key + ".json"))
        state = actual["state"]
        blocked = any(steps[k]["state"] != "succeeded" for k in spec["needs"])
        if (actual != steps[key] or state not in {"succeeded", "skipped", "failed", "incomplete"}
                or blocked != (state == "skipped") or (state == "succeeded" and actual["exitCode"] != 0)):
            raise ValueError("Inconsistent partial task " + key)
        if blocked:
            continue
        if state != "succeeded":
            failures.add(state)
        if document(run / f"decision-{count}.json") != {"action": "run", "step": key}:
            raise ValueError("Unexpected Script decision")
        count += 1
    if (not failures or ("incomplete" in failures) != (code == 2)
            or len(list(run.glob("decision-*.json"))) != count):
        raise ValueError("Incomplete partial Script history")
    return {"actionCount": count}, steps


def workflow_evidence(run, workflow, mode):
    """Keep the original DSH counter for consumers of historical runs."""
    count = verify_decisions(run, workflow, mode=mode)
    return {"decisionCount" if mode == "dsh" else "actionCount": count}


def decision_failure(session, run, reason):
    """Return a bounded category only. Never copy raw gateway or agent output."""
    if reason in {"Decision limit exceeded", "dsh output exceeds 64 KiB",
                  "Expected exactly one decision JSON line"}:
        return reason
    logs = list(run.glob("decision-*.log"))
    if logs:
        latest = max(logs, key=lambda p: p.stat().st_mtime_ns)
        with latest.open("rb") as stream:
            text = stream.read(65536)
        if b"message_stop" in text:
            return "DSH stream ended without message_stop"
    paths = list((session / "gateway").glob("dsh-gateway.*/proxy.jsonl"))
    if paths:
        latest = max(paths, key=lambda p: p.stat().st_mtime_ns)
        lines = latest.read_text(encoding="utf8", errors="replace").splitlines()
        for line in reversed(lines):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("event") == "transport_error":
                return "DSH gateway transport failure"
            if event.get("incomplete") and not event.get("retry"):
                return "DSH stream ended without message_stop"
            code = event.get("status")
            if isinstance(code, int) and 400 <= code <= 599:
                return f"DSH gateway HTTP {code}"
            break
    return "DSH decision failed. Inspect decision logs"
