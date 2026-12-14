"""Submit isolated DSH runs sequentially to the existing A2 Docker entry."""
import json
import os
import subprocess
import sys
from pathlib import Path

ENTRY = Path(__file__).resolve().parents[1] / "run-a2-docker-daily.sh"
IDS = tuple(f"TC-{n:02}" for n in range(1, 6))


def submit(config, environ):
    if not config or set(config) - set(IDS):
        raise ValueError("Expected a nonempty mapping of TC-01 through TC-05")
    if not environ.get("UCM_DAILY_WHEEL_BASE"):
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
        if name in {"TC-03", "TC-04"}:
            env["UCM_MOONCAKE_CONFIG"] = row["mooncake"]
        jobs.append((name, env))
    results = {}
    for name, env in jobs:
        print(f"Running {name}", flush=True)
        results[name] = subprocess.run(["bash", str(ENTRY), "dsh"], env=env).returncode
    print(json.dumps(results))
    return 2 if any(results.values()) else 0


if __name__ == "__main__":
    raise SystemExit(submit(json.loads(Path(sys.argv[1]).read_text()), os.environ))
