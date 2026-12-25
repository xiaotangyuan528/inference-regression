"""Weight identity, path selection, and format validation shared by install, launch and audit."""
from dataclasses import dataclass
from pathlib import PurePosixPath
import re

import ascend_checkpoint


@dataclass(frozen=True)
class Format:
    quantization: str = ""
    inspect_headers: bool = False
    validator: object = None


FORMATS = {
    "default": Format(),
    "fp8": Format(),
    "w8a8": Format("ascend", True, ascend_checkpoint.w8a8),
}


def validate(case, name_pattern):
    variant = case.get("variant", "default")
    variants = case.get("supported_variants", ["default"])
    if variant not in variants or set(variants) - FORMATS.keys():
        raise ValueError("Unsupported checkpoint variant")
    spec = case.get("checkpoint", {})
    if not isinstance(spec, dict) or set(spec) - {"id", "directory", "num_hidden_layers", "hidden_size", "text_model_type"}:
        raise ValueError("Invalid checkpoint fields")
    for field in ("id", "directory", "text_model_type"):
        if field in spec and not (isinstance(spec[field], str) and name_pattern.fullmatch(spec[field])):
            raise ValueError(f"Invalid checkpoint.{field}")
    layers = spec.get("num_hidden_layers")
    for key in ("num_hidden_layers", "hidden_size"):
        if key in spec and (type(spec[key]) is not int or spec[key] < 1):
            raise ValueError(f"Invalid checkpoint.{key}")
    weight_format = case.get("weight_format")
    if weight_format is not None:
        required = {"w8a8_mxfp8": ("vllm_ascend", "ascend"), "modelslim": ("sglang", "modelslim"),
                    "deepseek_fp8": ("sglang", None)}
        if (variant != "default" or not isinstance(weight_format, str)
                or required.get(weight_format) != (case["engine"], case["quantization"]) or not layers):
            raise ValueError("Inconsistent checkpoint weight_format, engine or quantization")
    fmt = FORMATS[variant]
    if fmt.validator and (not layers or not spec.get("directory") or case["quantization"] != fmt.quantization):
        raise ValueError(f"{variant} requires checkpoint.directory, num_hidden_layers and {fmt.quantization} quantization")


def binding(profile):
    """Explicit checkpoint IDs never fall back to another variant with the same API model name."""
    identifier = profile.get("checkpoint", {}).get("id")
    return ("checkpoints", identifier) if identifier else ("models", profile["model"])


def hint(profile):
    table, key = binding(profile)
    return f'{table}["{key}"]'


def bind(site, profile, path):
    table, key = binding(profile)
    site.setdefault(table, {})[key] = str(path)


def locate(profile, root, site, environment):
    table, key = binding(profile)
    for source, cfg in (("site", site), ("environment", environment)):
        mapping = cfg.get(table, {})
        if not isinstance(mapping, dict):
            raise ValueError(f"{source}.{table} should be a mapping")
        if key in mapping:
            path = mapping[key]
            if (not isinstance(path, str) or not PurePosixPath(path).is_absolute()
                    or ".." in PurePosixPath(path).parts):
                raise ValueError(f"请在 {hint(profile)} 填写模型完整目录的绝对路径")
            return path, f"{source}.{table}.{key}"
    directory = profile.get("checkpoint", {}).get("directory", key)
    return str(root / directory), "model_root/" + directory


def validate_metadata(model, case, config, variant):
    if not isinstance(config, dict) or config.get("model_type") != case["model_type"]:
        raise ValueError(f"{case['id']} requires model type {case['model_type']}")
    quantization = config.get("quantization_config") or {}
    if not isinstance(quantization, dict):
        raise ValueError("Invalid checkpoint quantization_config")
    method = quantization.get("quant_method")
    if variant not in FORMATS or variant not in case.get("supported_variants", ["default"]):
        raise ValueError(f"{case['id']} does not accept checkpoint variant {variant}")
    fmt = FORMATS[variant]
    result = dict(model_variant=variant, checkpoint_quantization=method)
    if fmt.validator:
        result["quantization_description_sha256"] = fmt.validator(model, case, config, method)
    elif variant == "fp8":
        if method != "fp8":
            raise ValueError("The FP8 variant requires an FP8-capable profile and a checkpoint configured for FP8")
        result["quantization"] = None
    elif case.get("quantization") == "ascend" and method == "fp8":
        raise ValueError("For this FP8 checkpoint, set UCM_DAILY_MODEL_VARIANT=fp8")
    if variant == "default":
        spec = case.get("checkpoint", {})
        # Multimodal checkpoints also include a vision stack. Validate the language stack only.
        text = config.get("text_config", config)
        if not isinstance(text, dict) or ("text_model_type" in spec and
                                         text.get("model_type") != spec["text_model_type"]):
            raise ValueError("Unexpected checkpoint text_config.model_type")
        weight_format = case.get("weight_format")
        if weight_format in ("w8a8_mxfp8", "modelslim"):
            nested = text.get("quantization_config") or {}
            if not isinstance(nested, dict):
                raise ValueError("Invalid text_config.quantization_config")
            result["quantization_description_sha256"] = ascend_checkpoint.modelslim(
                model, weight_format, method, nested.get("quant_method"))
            result["checkpoint_quantization"] = method or nested.get("quant_method") or weight_format
        if case.get("quantization") == "deepseek_v4_fp8" or weight_format == "deepseek_fp8":
            nested = text.get("quantization_config") or {}
            if not isinstance(nested, dict) or not (method or nested.get("quant_method")) or any(
                    value not in (None, "fp8", "deepseek_v4_fp8")
                    for value in (method, nested.get("quant_method"))):
                raise ValueError("Expected the DeepSeek V4 FP8 checkpoint")
            result["checkpoint_quantization"] = method or nested.get("quant_method")
        for key in ("num_hidden_layers", "hidden_size"):
            if key in spec and (type(text.get(key)) is not int or text[key] != spec[key]):
                raise ValueError(f"Expected checkpoint {key}={spec[key]}")
    return result


def verify(expected, actual):
    variant = expected.get("variant", "default")
    fmt = FORMATS[variant]
    weight_format = expected.get("weight_format")
    if weight_format:
        if (weight_format != actual.get("weight_format") or actual.get("quantization") != expected.get("quantization")
                or (weight_format == "deepseek_fp8" and actual.get("checkpoint_quantization") not in
                    ("fp8", "deepseek_v4_fp8"))
                or (weight_format != "deepseek_fp8" and not re.fullmatch(
                    "[0-9a-f]{64}", actual.get("quantization_description_sha256") or ""))):
            raise ValueError("Checkpoint weight_format mismatch")
    if actual.get("model_variant", "default") != variant:
        raise ValueError("Checkpoint variant mismatch")
    if fmt.validator and (actual.get("quantization") != fmt.quantization or not re.fullmatch(
            "[0-9a-f]{64}", actual.get("quantization_description_sha256", ""))):
        raise ValueError(f"{variant.upper()} checkpoint mismatch")
    if variant == "fp8" and (actual.get("checkpoint_quantization") != "fp8" or actual.get("quantization")):
        raise ValueError("FP8 checkpoint mismatch")
