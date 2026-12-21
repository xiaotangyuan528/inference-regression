"""Submit isolated daily runs sequentially to the existing A2 Docker entry."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
import plans
import npu_policy

ENTRY = Path(__file__).resolve().parents[1] / "run-a2-docker-daily.sh"


def catalog(cfg):
    if cfg.get("version") == 2:
        return tuple(cfg["catalog"])
    # Unversioned deployments predate suite discovery. New drafts must not change their scope.
    return tuple(plans.rules()["scope"])


def enabled_cases(cfg):
    available = catalog(cfg)
    if cfg.get("version") == 2:
        return tuple(cfg["enabled_cases"])
    if set(cfg.get("cases", {})) - set(available):
        raise ValueError("Unknown or empty case list")
    if "enabled_cases" not in cfg:
        return available
    selected = plans.names(cfg["enabled_cases"], plans.CASE_ID, "enabled_cases")
    if not set(selected) <= set(available):
        raise ValueError("Unknown enabled_cases")
    return tuple(name for name in available if name in selected)


def artifact(name, row=None):
    profile = (row or {}).get("profile") or plans.definition(name)
    if profile["id"] != name:
        raise ValueError("Profile identity mismatch")
    return plans.ARTIFACT[profile["connector"]]


def kinds(cfg):
    return {artifact(name, cfg["cases"][name]) for name in enabled_cases(cfg)}


def submit(config, environ, runner=None, *, mode="dsh"):
    plans.execution_mode({"mode": mode})
    if mode == "script":
        environ = {key: value for key, value in environ.items() if not key.startswith("UCM_DSH_")}
    if not config or not all(plans.CASE_ID.fullmatch(name) for name in config):
        raise ValueError("Expected a nonempty mapping of case IDs")
    moon = {name for name in config if artifact(name, config[name]) == "mooncake"}
    if set(config) & moon:
        if not environ.get("UCM_DAILY_MOONCAKE_BASE"):
            raise ValueError("Set UCM_DAILY_MOONCAKE_BASE to the plugin Release")
        for name in ("UCM_DAILY_SDK_SHA", "UCM_DAILY_MC_SHA"):
            if not re.fullmatch("[0-9a-f]{40}", environ.get(name, "")):
                raise ValueError(f"Missing source pin: {name}")
    if set(config) - moon and not environ.get("UCM_DAILY_WHEEL_BASE"):
        raise ValueError("Set UCM_DAILY_WHEEL_BASE to a fixed candidate Release")
    jobs = []
    for name, row in config.items():
        if not all(isinstance(row.get(k), str) and row[k] for k in ("image", "model", "devices")):
            raise ValueError(f"{name} requires image, model and devices strings")
        profile = row.get("profile") or plans.definition(name)
        env = dict(environ, UCM_DAILY_CASE=name, UCM_DAILY_IMAGE=row["image"],
                   UCM_MODEL=row["model"], UCM_TEST_NPU=row["devices"],
                   UCM_DAILY_MODEL_VARIANT=row.get("variant", profile.get("variant", "default")))
        env.pop("UCM_MOONCAKE_CONFIG", None)
        env.pop("UCM_RELEASE_LOCK", None)
        if row.get("launch_env"):
            # Also validate direct submissions which did not go through the site compiler.
            npu_policy.settings(row["profile"]["engine"], {"launch_env": row["launch_env"]}, {}, {})
            for key, value in row["launch_env"].items():
                env.setdefault(key, value)
        # Normal batches use the frozen read-only plan. A standalone submission has no plan mount.
        env.pop("UCM_DAILY_NPU_POLICY", None)
        policy = row.get("profile", {}).get("npu_policy")
        if runner is None and policy:
            env["UCM_DAILY_NPU_POLICY"] = json.dumps(policy)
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
        command = ["bash", str(ENTRY), mode]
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
