"""Resolve a named case into a validated per-run configuration."""
import json
import os
import re
import sys
from pathlib import Path

CASES = Path(__file__).with_name("cases")


def resolve(case_id, model, devices, visible_count=None, variant="default"):
    if not re.fullmatch(r"TC-[0-9]{2}", case_id):
        raise ValueError("Expected a case ID of the form TC-02")
    case = json.loads((CASES / f"{case_id}.json").read_text(encoding="utf-8"))
    case["prompt"] = json.loads((CASES / "workshop.json").read_text(encoding="utf-8"))
    if case["id"] != case_id:
        raise ValueError("Case ID does not match the profile")
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:,(?:0|[1-9][0-9]*))*", devices):
        raise ValueError("Expected a comma-separated list of Docker-visible NPU numbers")
    cards = devices.split(",")
    case.setdefault("npu_count", len(cards))
    case.setdefault("tensor_parallel_size", len(cards))
    if visible_count is not None and visible_count != len(cards):
        raise ValueError(f"Assigned {len(cards)} NPUs, but the runtime sees {visible_count}")
    if len(set(cards)) != len(cards) or len(cards) != case["npu_count"]:
        raise ValueError(f"{case_id} requires {case['npu_count']} distinct NPUs")
    if case["tensor_parallel_size"] != len(cards):
        raise ValueError("TP must match the assigned NPU count")
    model_config = json.loads((Path(model) / "config.json").read_text(encoding="utf-8"))
    if not isinstance(model_config, dict) or model_config.get("model_type") != case["model_type"]:
        raise ValueError(f"{case_id} requires model type {case['model_type']}")
    quantization = model_config.get("quantization_config") or {}
    if not isinstance(quantization, dict):
        raise ValueError("Invalid checkpoint quantization_config")
    checkpoint_quantization = quantization.get("quant_method")
    if variant == "fp8":
        if case_id != "TC-02" or checkpoint_quantization != "fp8":
            raise ValueError("The FP8 variant requires TC-02 and a checkpoint configured for FP8")
        # Match the validated baseline and let vLLM read the quantization from config.json.
        case["quantization"] = None
    elif variant != "default":
        raise ValueError(f"Unknown model variant: {variant}")
    elif case_id == "TC-02" and checkpoint_quantization == "fp8":
        raise ValueError("For this FP8 checkpoint, set UCM_DAILY_MODEL_VARIANT=fp8")
    return {**case, "model_path": model, "visible_devices": cards,
            "npu_selection": "explicit", "model_variant": variant,
            "checkpoint_quantization": checkpoint_quantization}


def engine_args(case):
    args = [
        "--served-model-name", case["model"],
        "--tensor-parallel-size", str(case["tensor_parallel_size"]),
        "--max-model-len", str(case["max_model_len"]),
        "--max-num-seqs", "1",
        "--enable-prefix-caching",
        "--enforce-eager",
    ]
    if case.get("reasoning_parser"):
        args.extend(("--reasoning-parser", case["reasoning_parser"]))
    if case["quantization"] is not None:
        args.extend(("--quantization", case["quantization"]))
    if case["expert_parallel"]:
        args.append("--enable-expert-parallel")
    return args


def main(argv):
    if argv[0] == "--engine-args":
        print("\n".join(engine_args(json.loads(Path(argv[1]).read_text(encoding="utf-8")))))
        return
    case_id, model, devices, output = argv
    variant = os.environ.get("UCM_DAILY_MODEL_VARIANT", "default")
    resolve(case_id, model, devices, variant=variant)
    os.environ["ASCEND_RT_VISIBLE_DEVICES"] = devices
    import torch
    import torch_npu  # noqa: F401 - registers torch.npu

    case = resolve(case_id, model, devices, torch.npu.device_count(), variant=variant)
    Path(output).write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
