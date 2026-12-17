"""Submit isolated DSH runs sequentially to the existing A2 Docker entry."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
from criteria import RULES

ENTRY = Path(__file__).resolve().parents[1] / "run-a2-docker-daily.sh"
PROFILES = ENTRY.parents[1] / "tasks" / "daily" / "cases"

IDS = tuple(RULES)


def enabled_cases(cfg):
    """Changing scope requires an explicit nonempty list. Legacy batches still require all cases."""
    if "enabled_cases" not in cfg:
        return IDS
    selected = cfg["enabled_cases"]
    if (not isinstance(selected, list) or not selected
            or any(not isinstance(name, str) or name not in IDS for name in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError("enabled_cases must list distinct IDs from TC-01 through TC-05")
    return tuple(name for name in IDS if name in selected)


def artifact(name):
    if name not in IDS:
        raise ValueError("Unknown case ID")
    profile = json.loads((PROFILES / (name + ".json")).read_text(encoding="utf8"))
    return {"ucm": "wheel", "mooncake": "mooncake"}[profile["connector"]]


def submit(config, environ, runner=None):
    if not config or set(config) - set(IDS):
        raise ValueError("Expected a nonempty mapping of TC-01 through TC-05")
    moon = {name for name in config if artifact(name) == "mooncake"}
    if set(config) & moon:
        if not environ.get("UCM_DAILY_MOONCAKE_BASE"):
            raise ValueError("Set UCM_DAILY_MOONCAKE_BASE to the plugin Release")
        for name in ("UCM_DAILY_SDK_SHA", "UCM_DAILY_MC_SHA"):
            if not re.fullmatch("[0-9a-f]{40}", environ.get(name, "")):
                raise ValueError(f"Missing source pin: {name}")
    if set(config) - moon and not environ.get("UCM_DAILY_WHEEL_BASE"):
        raise ValueError("Set UCM_DAILY_WHEEL_BASE to a fixed candidate Release")
    jobs = []
    for name in IDS:
        if name not in config:
            continue
        row = config[name]
        if not all(isinstance(row.get(k), str) and row[k] for k in ("image", "model", "devices")):
            raise ValueError(f"{name} requires image, model and devices strings")
        env = dict(environ, UCM_DAILY_CASE=name, UCM_DAILY_IMAGE=row["image"],
                   UCM_MODEL=row["model"], UCM_TEST_NPU=row["devices"],
                   UCM_DAILY_MODEL_VARIANT=row.get("variant", "default"))
        env.pop("UCM_MOONCAKE_CONFIG", None)
        env.pop("UCM_RELEASE_LOCK", None)
        if name in moon:
            env.pop("UCM_DAILY_WHEEL_BASE", None)
            env["UCM_MOONCAKE_CONFIG"] = row["mooncake"]
        else:
            env.pop("UCM_DAILY_MOONCAKE_BASE", None)
            env.pop("UCM_DAILY_MC_SHA", None)
        for key, var in (("port", "UCM_TEST_PORT"), ("ready_seconds", "UCM_ENGINE_READY_SECONDS"),
                         ("timeout_seconds", "UCM_DAILY_TIMEOUT"), ("shm_size", "UCM_SHM_SIZE"),
                         ("manifest_lock", "UCM_RELEASE_LOCK")):
            if key in row:
                env[var] = str(row[key])
        jobs.append((name, env))
    results = {}
    for name, env in jobs:
        print(f"Running {name}", flush=True)
        command = ["bash", str(ENTRY), "dsh"]
        results[name] = runner(name, command, env) if runner else subprocess.run(command, env=env).returncode
    print(json.dumps(results))
    # Preserve the workflow status priority across all selected cases.
    codes = set(results.values())
    if 3 in codes:
        return 3
    if codes - {0, 1}:
        return 2
    return 1 if 1 in codes else 0


if __name__ == "__main__":
    raise SystemExit(submit(json.loads(Path(sys.argv[1]).read_text()), os.environ))
