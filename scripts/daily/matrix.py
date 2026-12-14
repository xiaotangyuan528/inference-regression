"""Submit isolated DSH runs sequentially to the existing A2 Docker entry."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ENTRY = Path(__file__).resolve().parents[1] / "run-a2-docker-daily.sh"
IDS = tuple(f"TC-{n:02}" for n in range(1, 6))


def submit(config, environ):
    if not config or set(config) - set(IDS):
        raise ValueError("Expected a nonempty mapping of TC-01 through TC-05")
    moon = {"TC-03", "TC-04"}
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
        if name in moon:
            env.pop("UCM_DAILY_WHEEL_BASE", None)
            env["UCM_MOONCAKE_CONFIG"] = row["mooncake"]
        else:
            env.pop("UCM_DAILY_MOONCAKE_BASE", None)
        jobs.append((name, env))
    results = {}
    for name, env in jobs:
        print(f"Running {name}", flush=True)
        results[name] = subprocess.run(["bash", str(ENTRY), "dsh"], env=env).returncode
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
