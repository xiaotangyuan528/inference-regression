"""Resolve a named case into a validated per-run configuration."""
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

import plans
import checkpoints
import connector_adapters
from engine_adapters import engine_args
import npu_policy


def check_visible(cards, count):
    if count is not None and count != len(cards):
        raise ValueError(f"Assigned {len(cards)} NPUs, but the runtime sees {count}")


def resolve(case_id, model, devices, visible_count=None, variant=None, profile=None):
    case = dict(profile) if profile is not None else plans.definition(case_id)
    if case["id"] != case_id:
        raise ValueError("Case ID does not match the profile")
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:,(?:0|[1-9][0-9]*))*", devices):
        raise ValueError("Expected a comma-separated list of Docker-visible NPU numbers")
    cards = devices.split(",")
    case.setdefault("npu_count", len(cards))
    case.setdefault("tensor_parallel_size", len(cards))
    check_visible(cards, visible_count)
    if len(set(cards)) != len(cards) or len(cards) != case["npu_count"]:
        raise ValueError(f"{case_id} requires {case['npu_count']} distinct NPUs")
    if case["tensor_parallel_size"] * case.get("data_parallel_size", 1) != len(cards):
        raise ValueError("TP × DP must match the assigned NPU count")
    raw = (Path(model) / "config.json").read_bytes()
    model_config = json.loads(raw)
    if variant is None:
        variant = case.get("variant", "default")
    metadata = checkpoints.validate_metadata(model, case, model_config, variant)
    return {**case, **metadata, "model_config_sha256": hashlib.sha256(raw).hexdigest(),
            "model_path": model, "visible_devices": cards, "npu_selection": "explicit"}


def main(argv):
    if argv[0] == "--artifact":
        print(connector_adapters.artifact(plans.read(Path(argv[1]))).kind)
        return
    if argv[0] == "--engine-args":
        print("\n".join(engine_args(json.loads(Path(argv[1]).read_text(encoding="utf-8")))))
        return
    case_id, model, devices, output = argv
    variant = os.environ.get("UCM_DAILY_MODEL_VARIANT")
    plan = os.environ.get("UCM_CASE_PLAN")
    profile = plans.read(Path(plan)) if plan else plans.definition(case_id)
    if not plan and os.environ.get("UCM_DAILY_NPU_POLICY"):
        profile["npu_policy"] = json.loads(os.environ["UCM_DAILY_NPU_POLICY"])
        npu_policy.arguments(profile)
    case = resolve(case_id, model, devices, variant=variant, profile=profile)
    minimum = case.get("host_limits", {}).get("min_shm_gib")
    if minimum:
        case["shm_capacity_bytes"] = shutil.disk_usage("/dev/shm").total
        if case["shm_capacity_bytes"] < minimum * 2**30:
            raise ValueError(f"容器 /dev/shm 需要至少 {minimum} GiB")
    os.environ["ASCEND_RT_VISIBLE_DEVICES"] = devices
    import torch
    import torch_npu  # noqa: F401 - registers torch.npu

    check_visible(case["visible_devices"], torch.npu.device_count())
    Path(output).write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(str(error)) from error
