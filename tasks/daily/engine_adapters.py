"""Engine entry points. Keep launch flags and image requirements out of the workflow."""
from dataclasses import dataclass
import json
from typing import Callable
import sys

import connector_adapters as connectors


@dataclass(frozen=True)
class Engine:
    modules: tuple
    memory: tuple
    command: Callable
    tp_flag: str
    variants: tuple = ("default",)
    quantizations: tuple = (None,)
    expert_flag: str = ""
    parser_flag: str = ""
    quant_flag: str = ""


def engine_options(case):
    """Allow only typed adapter options, never raw CLI arguments from profiles."""
    if "engine_options" not in case:
        return []
    options = case["engine_options"]
    if (case["engine"] != "vllm_ascend" or not isinstance(options, dict)
            or set(options) != {"fusion_ops_gmmswigluquant"}
            or type(options["fusion_ops_gmmswigluquant"]) is not bool):
        raise ValueError("无效的 engine_options，vLLM-Ascend 融合开关须为布尔值")
    config = {"ascend_fusion_config": options}
    return ["--additional-config", json.dumps(config, sort_keys=True, separators=(",", ":"))]


def validate_launch(case):
    engine_options(case)
    engine = ENGINES[case["engine"]]
    variant = case.get("model_variant", case.get("variant", "default"))
    if (variant not in engine.variants or case.get("quantization") not in engine.quantizations
            or (case.get("expert_parallel") and not engine.expert_flag)
            or (case.get("reasoning_parser") and not engine.parser_flag)):
        raise ValueError(f'{case["engine"]} 无法按声明的权重、量化、专家并行或解析器参数启动，请核对用例')


def required_flags(case):
    """Describe required option/value pairs independently of the generated command."""
    validate_launch(case)
    engine = ENGINES[case["engine"]]
    if "engine_options" in case:
        yield engine_options(case), "引擎配置"
    if case.get("tensor_parallel_size"):
        yield [engine.tp_flag, str(case["tensor_parallel_size"])], "并行度"
    if case.get("expert_parallel"):
        yield [engine.expert_flag], "专家并行"
    if case.get("quantization") and case.get("model_variant", case.get("variant")) != "fp8":
        yield [engine.quant_flag, case["quantization"]], "量化"
    if case.get("reasoning_parser"):
        yield [engine.parser_flag, case["reasoning_parser"]], "解析器"


def engine_args(case):
    import npu_policy
    validate_launch(case)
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
    args.extend(engine_options(case))
    args.extend(npu_policy.arguments(case))
    return args


def vllm(case, session, address, transfer, env):
    connector = connectors.vllm_transfer(case, session, transfer, env)
    return ["vllm", "serve", case["model_path"], *address, *connector, *engine_args(case)]


def sglang(case, session, address, transfer, env):
    import npu_policy
    validate_launch(case)
    args = [
        sys.executable, "-m", "sglang.launch_server", "--model-path", case["model_path"],
        *address, "--served-model-name", case["model"], "--device", "npu",
        "--tp-size", str(case["tensor_parallel_size"]), "--context-length", str(case["max_model_len"]),
        "--enable-metrics",
        *npu_policy.arguments(case),
    ]
    return args + connectors.sglang_transfer(case, session, transfer, env)


ENGINES = {
    "vllm_ascend": Engine(
        ("vllm", "vllm_ascend"), ("gpu_memory_utilization", "--gpu-memory-utilization"),
        vllm, "--tensor-parallel-size", variants=("default", "fp8", "w8a8"),
        quantizations=(None, "ascend"), expert_flag="--enable-expert-parallel",
        parser_flag="--reasoning-parser", quant_flag="--quantization"),
    "sglang": Engine(("sglang",), ("mem_fraction_static", "--mem-fraction-static"), sglang, "--tp-size"),
}
