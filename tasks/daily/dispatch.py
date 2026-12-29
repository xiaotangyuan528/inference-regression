"""Invoke a trusted daily task and record successful handoffs within the run."""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from connector_adapters import ARTIFACTS, input_artifact
from scenarios import ACTIONS, invocations, report_phases

HERE = Path(__file__).resolve().parent


def run(profile, step, args, output, run_id):
    task = profile["tasks"][step]
    artifacts = profile["artifacts"]
    handoffs = output / "handoffs"
    handoffs.mkdir(exist_ok=True)
    env = dict(os.environ, DAILY_ACTION_ID=step, DAILY_ENGINE_LOG=task.get("engine_log", ""),
               DAILY_WRITE_STEP=task.get("writer", "write"))
    for key in set(task["inputs"] + task["outputs"]):
        relative = Path(artifacts[key])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Invalid artifact path for {key}")
        env["DAILY_" + key.upper()] = str(output / relative)
    for key in task["inputs"]:
        record = json.loads((handoffs / (key + ".json")).read_text())
        if (record["runId"] != run_id or record["path"] != artifacts[key]
                or (key in task.get("producers", {}) and record.get("producer") != task["producers"][key])
                or not (output / record["path"]).exists()):
            raise ValueError(f"Invalid input {key} for {step}")
    handler = HERE / task["handler"]
    executable = sys.executable if handler.suffix == ".py" else "bash"
    rc = subprocess.run([executable, str(handler), task.get("action", step), *args], env=env).returncode
    if rc:
        return rc if rc > 0 else 128 - rc
    for key in task["outputs"]:
        if not (output / artifacts[key]).exists():
            raise ValueError(f"Missing {key} after {step}")
        target = handoffs / (key + ".json")
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(runId=run_id, producer=step, path=artifacts[key])) + "\n")
        tmp.replace(target)
    return 0


def bind_steps(profile, case):
    """Map each generated step ID to its trusted action and producer-specific artifacts."""
    templates = profile["tasks"]
    tasks = {k: v for k, v in templates.items() if k not in ACTIONS}
    paths = profile["artifacts"]
    producers = {}
    for node in invocations(case):
        name, action = node.step, node.action
        task = dict(templates[action], action=action, engine_log=node.engine_log, writer=node.writer)
        inputs = list(task["inputs"])
        if action == "readback":
            suffix = node.writer[len("write"):]
            inputs = [k + suffix if k in templates["write"]["outputs"] else k for k in inputs]
        if action == "verify":
            inputs = [p for p in report_phases(case) if p != "verify"]
        if action == "perf_measure":
            seed = "perf_seed" + name[len(action):]
            if seed in producers:
                inputs.append(seed)
        elif action == "restart" and "perf_seed" in producers and "perf_seed" in next(
                step["needs"] for step in case["workflow"] if step["id"] == name):
            inputs.append("perf_seed")
        task["inputs"] = inputs
        task["producers"] = {k: producers[k] for k in inputs if k in producers}
        outputs = []
        for key in task["outputs"]:
            slot = key
            if ACTIONS[action].report:
                slot = key + name[len(action):]
                paths[slot] = name + "/" + paths[key].split("/", 1)[1]
            producers[slot] = name
            outputs.append(slot)
        task["outputs"] = outputs
        tasks[name] = task
    profile["tasks"] = tasks


def load_profile(kind):
    profile = json.loads((HERE / "profile.json").read_text())
    for action, spec in ACTIONS.items():
        task = profile["tasks"].get(action)
        if not task or (spec.report and (action not in task["outputs"] or
                        profile["artifacts"].get(action) != action + "/test-report.json")):
            raise ValueError(f"Missing registered action or report handoff for {action}")
    spec = input_artifact(kind)
    spec.bind(profile)
    case_path = os.environ.get("UCM_CASE_PLAN")
    if case_path:
        case = json.loads(Path(case_path).read_bytes())
        if case.get("connector") and ARTIFACTS.get(case["connector"]) != spec.kind:
            raise ValueError("Connector does not match the selected artifact")
        bind_steps(profile, case)
    return profile


if __name__ == "__main__":
    profile = load_profile(os.environ.get("UCM_ARTIFACT_KIND"))
    raise SystemExit(run(profile, sys.argv[1], sys.argv[2:], Path(os.environ["RUN_OUTPUT"]), os.environ["RUN_ID"]))
