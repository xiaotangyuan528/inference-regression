"""Engine entry points. Keep launch flags and image requirements out of the workflow."""
from dataclasses import dataclass
import json
from typing import Callable
import sys

import connector_adapters as connectors

DEFAULT_MAX_SEQS = 1


@dataclass(frozen=True)
class Engine:
    modules: tuple
    memory: tuple
    command: Callable
    tp_flag: str
    context_flag: str
    variants: tuple = ("default",)
    quantizations: tuple = (None,)
    expert_flag: str = ""
    parser_flag: str = ""
    quant_flag: str = ""
    # Imported on an assigned device, never during the device-free Docker build.
    device_imports: tuple = ()


# Only imports selected by a reviewed backend may be requested from a trial image.
# Some dispatchers defer optional import errors until the first MoE layer.
SGLANG_MOE_IMPORTS = {
    "deepep": ("deep_ep:Buffer", "deep_ep:Config"),
    "ascend_ops": (
        "sglang.srt.layers.moe.token_dispatcher.ascend_ops:AscendOpsDispatcher",
        "torch_npu:npu_moe_distribute_dispatch_v2",
        "torch_npu:npu_moe_distribute_combine_v2",
    ),
}


def device_requirements(case):
    imports = ENGINES[case["engine"]].device_imports
    if case["engine"] == "sglang":
        backend = case.get("engine_options", {}).get("moe_a2a_backend")
        if backend is not None:
            if not isinstance(backend, str) or backend not in SGLANG_MOE_IMPORTS:
                raise ValueError("Invalid SGLang engine_options.moe_a2a_backend")
            imports += SGLANG_MOE_IMPORTS[backend]
    return imports


def sglang_options(case, options):
    """Allow only reviewed SGLang flags. No profile can replace the model, linker, or device."""
    choices = {
        "attention_backend": ("dsv4", "ascend"), "moe_a2a_backend": tuple(SGLANG_MOE_IMPORTS),
        "kv_cache_dtype": ("fp8_e4m3",), "dtype": ("bfloat16",),
        "speculative_algorithm": ("DSPARK",), "speculative_draft_attention_backend": ("ascend",),
    }
    flags = {"enable_dp_lm_head", "disable_multimodal", "language_model_only",
             "disable_shared_experts_fusion"}
    positive = {"page_size", "max_running_requests", "watchdog_timeout", "max_prefill_tokens",
                "chunked_prefill_size", "speculative_num_draft_tokens", "speculative_dspark_block_size",
                "attn_dp_size", "ep_size"}
    if not isinstance(options, dict) or not options:
        raise ValueError("Invalid SGLang engine_options")
    if "attn_dp_size" in options or "ep_size" in options:
        tp = case.get("tensor_parallel_size")
        if type(tp) is not int or tp < 1:
            raise ValueError("SGLang parallel settings require a positive tensor_parallel_size")
    if (options.get("moe_a2a_backend") == "ascend_ops" and "ep_size" in options
            and options["ep_size"] != case["tensor_parallel_size"]):
        raise ValueError("SGLang ascend_ops requires ep_size to match tensor_parallel_size")
    for key, value in options.items():
        if key in flags and value is True:
            yield ["--" + key.replace("_", "-")]
            continue
        if key in positive and type(value) is int and value > 0:
            if key in ("attn_dp_size", "ep_size") and case["tensor_parallel_size"] % value:
                raise ValueError(f"SGLang {key} must divide tensor_parallel_size")
        elif (key == "moe_ascend_ops_config" and options.get("moe_a2a_backend") == "ascend_ops"
              and isinstance(value, dict) and set(value) == {"prefill", "decode"}
              and value["prefill"] in ("allgather", "alltoallv") and value["decode"] == "low_latency"):
            value = json.dumps(value, sort_keys=True, separators=(",", ":"))
        elif key not in choices or value not in choices[key]:
            raise ValueError(f"Invalid SGLang engine_options.{key}")
        yield ["--" + key.replace("_", "-"), str(value)]
    if any(key.startswith("speculative_") for key in options):
        if (options.get("speculative_algorithm") != "DSPARK"
                or options.get("speculative_num_draft_tokens") != options.get("speculative_dspark_block_size", -1) + 1):
            raise ValueError("Invalid DSPARK draft/block sizes")


def option_groups(case):
    """Check each group separately on both starts."""
    if "engine_options" not in case:
        return
    options = case["engine_options"]
    if case["engine"] == "sglang":
        yield from sglang_options(case, options)
        return
    if case["engine"] != "vllm_ascend" or not isinstance(options, dict) or not options:
        raise ValueError("Invalid vLLM-Ascend engine_options")
    for key, value in options.items():
        if key == "fusion_ops_gmmswigluquant" and type(value) is bool:
            key, value = "additional_config", {"ascend_fusion_config": {key: value}}
        elif key == "prefix_caching" and type(value) is bool:
            yield ["--enable-prefix-caching" if value else "--no-enable-prefix-caching"]
            continue
        elif key == "enable_chunked_prefill" and value is True:
            yield ["--enable-chunked-prefill"]
            continue
        elif (key == "mamba_cache_mode" and value == "align"
              and options.get("prefix_caching") is True):
            pass
        elif key in ("block_size", "max_num_batched_tokens") and type(value) is int and value > 0:
            value = str(value)
        elif key == "kv_cache_dtype" and value == "fp8":
            pass
        elif (key == "limit_mm_per_prompt" and isinstance(value, dict)
              and set(value) == {"image", "video"} and all(type(v) is int and v >= 0 for v in value.values())):
            pass
        elif key == "tokenizer_mode" and value == "deepseek_v41":
            pass
        elif (key == "engram_config" and isinstance(value, dict)
              and set(value) == {"cpu_offload", "dp_shared_memory"}
              and all(type(v) is bool for v in value.values())):
            pass
        elif (key == "speculative_config" and isinstance(value, dict)
              and set(value) == {"method", "num_speculative_tokens", "enforce_eager"}
              and value["method"] in ("dspark", "deepseek_mtp") and value["enforce_eager"] is True
              and type(value["num_speculative_tokens"]) is int and value["num_speculative_tokens"] > 0):
            pass
        else:
            raise ValueError(f"Invalid vLLM-Ascend engine_options.{key}")
        if isinstance(value, dict):
            value = json.dumps(value, sort_keys=True, separators=(",", ":"))
        yield ["--" + key.replace("_", "-"), value]


def engine_options(case):
    return [token for group in option_groups(case) for token in group]


def validate_launch(case):
    engine_options(case)
    engine = ENGINES[case["engine"]]
    variant = case.get("model_variant", case.get("variant", "default"))
    if (variant not in engine.variants or case.get("quantization") not in engine.quantizations
            or ("data_parallel_size" in case and (case["engine"] != "vllm_ascend"
                or type(case["data_parallel_size"]) is not int or case["data_parallel_size"] < 1))
            or (case.get("expert_parallel") and not engine.expert_flag)
            or (case.get("reasoning_parser") and not engine.parser_flag)):
        raise ValueError(f'{case["engine"]} 无法按声明的权重、量化、专家并行或解析器参数启动，请核对用例')


def default_prefix_flags(case):
    """Use the same implicit prefix policy when building and reviewing a vLLM command."""
    if case["engine"] == "vllm_ascend" and "prefix_caching" not in case.get("engine_options", {}):
        return ["--enable-prefix-caching"]
    return []


def required_flags(case):
    """Describe required option/value pairs independently of the generated command."""
    validate_launch(case)
    engine = ENGINES[case["engine"]]
    for group in option_groups(case):
        yield group, "引擎配置"
    if case.get("report_version") == 2 and (prefix := default_prefix_flags(case)):
        yield prefix, "本地前缀缓存"
    if "max_num_seqs" in case:
        yield ["--max-num-seqs", str(case["max_num_seqs"])], "序列并发"
    if "data_parallel_size" in case:
        yield ["--data-parallel-size", str(case["data_parallel_size"])], "数据并行度"
    if case.get("tensor_parallel_size"):
        yield [engine.tp_flag, str(case["tensor_parallel_size"])], "并行度"
    if case.get("report_version") == 2 or "max_num_seqs" in case:
        yield [engine.context_flag, str(case["max_model_len"])], "上下文长度"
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
        "--max-num-seqs", str(case.get("max_num_seqs", DEFAULT_MAX_SEQS)),
    ]
    args.extend(default_prefix_flags(case))
    args.append("--enforce-eager")
    if "data_parallel_size" in case:
        args.extend(("--data-parallel-size", str(case["data_parallel_size"])))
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
        "--enable-metrics", *engine_options(case), *npu_policy.arguments(case),
    ]
    return args + connectors.sglang_transfer(case, session, transfer, env)


ENGINES = {
    "vllm_ascend": Engine(
        ("vllm", "vllm_ascend"), ("gpu_memory_utilization", "--gpu-memory-utilization"),
        vllm, "--tensor-parallel-size", "--max-model-len", variants=("default", "fp8", "w8a8"),
        quantizations=(None, "ascend", "deepseek_v4_fp8"), expert_flag="--enable-expert-parallel",
        parser_flag="--reasoning-parser", quant_flag="--quantization"),
    "sglang": Engine(("sglang",), ("mem_fraction_static", "--mem-fraction-static"), sglang, "--tp-size", "--context-length",
                     device_imports=("sglang.launch_server", "sglang.srt.model_loader", "sgl_kernel_npu")),
}
