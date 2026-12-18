"""Validated per-engine NPU budgets. Sharing is opt-in, independent of the controller."""
import re

BUDGETS = {
    "vllm_ascend": ("gpu_memory_utilization", "--gpu-memory-utilization"),
    "sglang": ("mem_fraction_static", "--mem-fraction-static"),
}
FIELDS = {"exclusive", *(field for field, _ in BUDGETS.values())}
LAUNCH_ENV = {
    "UCM_ASCEND_INIT": r"[01]",
    "HCCL_OP_EXPANSION_MODE": r"AIV|AI_CPU|HOST",
    "HCCL_BUFFSIZE": r"[1-9][0-9]{0,4}",
    "PYTORCH_NPU_ALLOC_CONF": r"expandable_segments:(True|False)",
}


def settings(engine, tuning, resources, overrides):
    """A case can request a higher HBM floor, never relax site isolation or inject commands."""
    field, _ = BUDGETS[engine]
    if not isinstance(tuning, dict) or set(tuning) - {field, "min_free_hbm_mb", "launch_env"}:
        raise ValueError("Invalid per-engine resource profile")
    validate(tuning)
    selected = {}
    if field in tuning:
        selected[field] = overrides.get(field, tuning[field])
    if "min_free_hbm_mb" in tuning:
        floors = (resources["min_free_hbm_mb"], tuning["min_free_hbm_mb"])
        if any(type(v) is not int or v <= 0 for v in floors):
            raise ValueError("resources.min_free_hbm_mb 需填写正整数")
        selected["min_free_hbm_mb"] = max(floors)
    if "launch_env" in tuning:
        env = tuning["launch_env"]
        if (not isinstance(env, dict) or any(k not in LAUNCH_ENV or not isinstance(v, str)
                or not re.fullmatch(LAUNCH_ENV[k], v) for k, v in env.items())):
            raise ValueError("Invalid launch_env NPU settings")
        selected["launch_env"] = env
    return selected


def validate(resources):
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
    return profile


def arguments(profile):
    policy = profile.get("npu_policy")
    if policy is None:
        return []
    field, flag = BUDGETS[profile["engine"]]
    if not isinstance(policy, dict) or set(policy) != {"exclusive", field}:
        raise ValueError("Invalid engine memory policy")
    validate(policy)
    return [flag, str(policy[field])]
