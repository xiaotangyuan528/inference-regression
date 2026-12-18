"""Invoke a trusted daily task and record successful handoffs within the run."""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from connector_adapters import ARTIFACTS, INSTALLERS
from scenarios import report_phases

HERE = Path(__file__).resolve().parent


def run(profile, step, args, output, run_id):
    task = profile["tasks"][step]
    artifacts = profile["artifacts"]
    handoffs = output / "handoffs"
    handoffs.mkdir(exist_ok=True)
    env = dict(os.environ)
    for key in set(task["inputs"] + task["outputs"]):
        relative = Path(artifacts[key])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Invalid artifact path for {key}")
        env["DAILY_" + key.upper()] = str(output / relative)
    for key in task["inputs"]:
        record = json.loads((handoffs / (key + ".json")).read_text())
        if (record["runId"] != run_id or record["path"] != artifacts[key]
                or not (output / record["path"]).exists()):
            raise ValueError(f"Invalid input {key} for {step}")
    handler = HERE / task["handler"]
    executable = sys.executable if handler.suffix == ".py" else "bash"
    rc = subprocess.run([executable, str(handler), step, *args], env=env).returncode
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


def load_profile(kind):
    profile = json.loads((HERE / "profile.json").read_text())
    artifact = ARTIFACTS.get(kind, kind or "wheel")
    profile["tasks"]["install"]["handler"] = INSTALLERS[artifact]
    case_path = os.environ.get("UCM_CASE_PLAN")
    if case_path:
        case = json.loads(Path(case_path).read_bytes())
        profile["tasks"]["verify"]["inputs"] = [p for p in report_phases(case) if p != "verify"]
    if artifact == "mooncake":
        profile["artifacts"]["checksum"] = "mooncake.sha256"
        profile["artifacts"]["plugin"] = profile["artifacts"].pop("wheel")
        for task in profile["tasks"].values():
            for group in ("inputs", "outputs"):
                task[group] = ["plugin" if key == "wheel" else key for key in task[group]]
    return profile


if __name__ == "__main__":
    profile = load_profile(os.environ.get("UCM_ARTIFACT_KIND"))
    raise SystemExit(run(profile, sys.argv[1], sys.argv[2:], Path(os.environ["RUN_OUTPUT"]), os.environ["RUN_ID"]))
