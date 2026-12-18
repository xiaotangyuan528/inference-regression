"""Validated per-engine NPU budgets. Sharing is opt-in, independent of the controller."""

BUDGETS = {
    "vllm_ascend": ("gpu_memory_utilization", "--gpu-memory-utilization"),
    "sglang": ("mem_fraction_static", "--mem-fraction-static"),
}
FIELDS = {"exclusive", *(field for field, _ in BUDGETS.values())}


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
