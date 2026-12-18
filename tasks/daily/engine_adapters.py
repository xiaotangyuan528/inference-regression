"""Engine entry points. Keep launch flags and image requirements out of the workflow."""
from dataclasses import dataclass
from typing import Callable
import sys

import connector_adapters as connectors


@dataclass(frozen=True)
class Engine:
    modules: tuple
    memory: tuple
    command: Callable


def engine_args(case):
    import npu_policy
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
    args.extend(npu_policy.arguments(case))
    return args


def vllm(case, session, address, transfer, env):
    connector = connectors.vllm_transfer(case, session, transfer, env)
    return ["vllm", "serve", case["model_path"], *address, *connector, *engine_args(case)]


def sglang(case, session, address, transfer, env):
    import npu_policy
    args = [
        sys.executable, "-m", "sglang.launch_server", "--model-path", case["model_path"],
        *address, "--served-model-name", case["model"], "--device", "npu",
        "--tp-size", str(case["tensor_parallel_size"]), "--context-length", str(case["max_model_len"]),
        "--enable-metrics",
        *npu_policy.arguments(case),
    ]
    return args + connectors.sglang_transfer(case, session, transfer, env)


ENGINES = {
    "vllm_ascend": Engine(("vllm", "vllm_ascend"), ("gpu_memory_utilization", "--gpu-memory-utilization"), vllm),
    "sglang": Engine(("sglang",), ("mem_fraction_static", "--mem-fraction-static"), sglang),
}
