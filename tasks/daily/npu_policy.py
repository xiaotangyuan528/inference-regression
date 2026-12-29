"""Validated per-engine NPU budgets. The site chooses sharing independently of the controller."""
import re

from engine_adapters import ENGINES

BUDGETS = {name: engine.memory for name, engine in ENGINES.items()}
HOST_LIMITS = {"min_host_available_gib", "min_shm_gib"}
FIELDS = {"exclusive", "launch_env", *HOST_LIMITS, *(field for field, _ in BUDGETS.values())}
LAUNCH_ENV = {
    # 0 keeps the direct shell, 1 sources the legacy toolkit, image delegates to the vendor ENTRYPOINT.
    "UCM_ASCEND_INIT": r"[01]|image",
    "HCCL_OP_EXPANSION_MODE": r"AIV|AI_CPU|HOST|CCU_SCHED",
    "HCCL_BUFFSIZE": r"[1-9][0-9]{0,4}",
    "DEEPEP_HCCL_BUFFSIZE": r"[1-9][0-9]{0,4}",
    "VLLM_USE_V2_MODEL_RUNNER": r"[01]",
    "SGLANG_RAGGED_VERIFY_MODE": r"static",
    "SGLANG_HICACHE_MOONCAKE_REUSE_TE": r"[01]",
    "ASCEND_USE_FIA": r"[01]",
    "PYTHONHASHSEED": r"0",
    "TASK_QUEUE_ENABLE": r"[01]",
    "OMP_PROC_BIND": r"true|false",
    "OMP_NUM_THREADS": r"[1-9][0-9]{0,2}",
    "HCCL_CONNECT_TIMEOUT": r"[1-9][0-9]{0,4}",
    "HCCL_EXEC_TIMEOUT": r"[1-9][0-9]{0,4}",
    "VLLM_EXECUTE_MODEL_TIMEOUT_SECONDS": r"[1-9][0-9]{0,4}",
    "VLLM_ENGINE_READY_TIMEOUT_S": r"[1-9][0-9]{0,4}",
    "PYTORCH_NPU_ALLOC_CONF": r"expandable_segments:(True|False)",
}


def settings(engine, tuning, resources, overrides, *, engine_defaults=None):
    """A case can request a higher HBM floor, never relax site isolation or inject commands."""
    field, _ = BUDGETS[engine]
    if not isinstance(tuning, dict) or set(tuning) - {field, "min_free_hbm_mb", "launch_env", "shm_size", *HOST_LIMITS}:
        raise ValueError("Invalid per-engine resource profile")
    validate(tuning)
    selected = {}
    if field in tuning:
        selected[field] = overrides.get(field, tuning[field])
    if "shm_size" in tuning:
        selected["shm_size"] = overrides.get("shm_size", tuning["shm_size"])
    for key in HOST_LIMITS & tuning.keys():
        selected[key] = max(resources.get(key, 0), tuning[key])
    if "min_free_hbm_mb" in tuning:
        floors = (resources["min_free_hbm_mb"], tuning["min_free_hbm_mb"])
        if any(type(v) is not int or v <= 0 for v in floors):
            raise ValueError("resources.min_free_hbm_mb 需填写正整数")
        selected["min_free_hbm_mb"] = max(floors)
    settings_by_source = (("environment", resources.get("launch_env", {})),
                          ("engine", (engine_defaults or {}).get("launch_env", {})),
                          ("profile", tuning.get("launch_env", {})),
                          ("site", overrides.get("launch_env", {})))
    effective, origins = {}, {}
    for source, values in settings_by_source:
        validate_launch(values)
        effective.update(values)
        origins.update(dict.fromkeys(values, source))
    if effective:
        selected.update(launch_env=effective, launch_env_source=origins)
    return selected


def validate_launch(values):
    if not isinstance(values, dict) or any(
            key not in LAUNCH_ENV or not isinstance(v, str) or not re.fullmatch(LAUNCH_ENV[key], v)
            for key, v in values.items()):
        raise ValueError("Invalid launch_env NPU settings")


def validate(resources):
    validate_launch(resources.get("launch_env", {}))
    for key in HOST_LIMITS & resources.keys():
        if type(resources[key]) is not int or resources[key] <= 0:
            raise ValueError(f"resources.{key} 需填写正整数")
    exclusive = resources.get("exclusive", True)
    if type(exclusive) is not bool:
        raise ValueError("resources.exclusive 只能填写 true 或 false")
    for field, _ in BUDGETS.values():
        if field not in resources:
            continue
        value = resources[field]
        if type(value) not in (float, int) or not 0 < value <= 1 or (not exclusive and value == 1):
            raise ValueError(f"resources.{field} 需为大于 0 且不超过 1 的数值，共享时必须小于 1")


def bind(profile, resources):
    """Keep the original exclusive profile byte-compatible unless an override is requested."""
    validate(resources)
    field, _ = BUDGETS[profile["engine"]]
    exclusive = resources.get("exclusive", True)
    if not exclusive or field in resources:
        profile = dict(profile, npu_policy={"exclusive": exclusive, field: resources.get(field, 0.80)})
    if HOST_LIMITS & resources.keys():
        profile = dict(profile, host_limits={k: resources[k] for k in HOST_LIMITS if k in resources})
    return profile


def verify_host_limits(expected, actual, resources):
    limits = expected.get("host_limits", {})
    if limits != actual.get("host_limits", {}):
        raise ValueError("Host memory policy differs from the plan")
    for key, value, label in (("min_host_available_gib", resources.get("hostAvailableBytes"), "MemAvailable"),
                              ("min_shm_gib", actual.get("shm_capacity_bytes"), "/dev/shm")):
        if key in limits and (type(value) is not int or value < limits[key] * 2**30):
            raise ValueError(f"Missing or insufficient {label} evidence")


def arguments(profile):
    policy = profile.get("npu_policy")
    if policy is None:
        return []
    field, flag = BUDGETS[profile["engine"]]
    if not isinstance(policy, dict) or set(policy) != {"exclusive", field}:
        raise ValueError("Invalid engine memory policy")
    validate(policy)
    return [flag, str(policy[field])]


if __name__ == "__main__":
    # Docker forwards these names only. Never print settings or inspect the host environment.
    print("\n".join(LAUNCH_ENV))
