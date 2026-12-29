"""Weight identity, path selection, and format validation shared by install, launch and audit."""
from dataclasses import dataclass
import hashlib
import json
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

# Engine flags describe how to start, while metadata and evidence describe what was mounted.
@dataclass(frozen=True)
class WeightFormat:
    launches: tuple
    digests: tuple = ()
    indexed: bool = False
    allow_replicas: bool = False


DESCRIPTION = ("quantizationDescriptionSha256", "quantization_description_sha256")
WEIGHT_FORMATS = {
    "deepseek_fp8": WeightFormat((("sglang", None),)),
    "w8a8_mxfp8": WeightFormat((("vllm_ascend", "ascend"),), (DESCRIPTION,)),
    "modelslim_w4a8": WeightFormat((("vllm_ascend", "ascend"), ("sglang", None)), (
        DESCRIPTION, ("weightIndexSha256", "weight_index_sha256"),
        ("weightHeadersSha256", "weight_headers_sha256")), indexed=True, allow_replicas=True),
}


def indexed(profile):
    fmt = WEIGHT_FORMATS.get(profile.get("weight_format"))
    return bool(fmt and fmt.indexed)


def inspect_headers(row):
    return indexed(row.get("profile") or {}) or FORMATS[row.get("variant", "default")].inspect_headers


def host_evidence(profile, resolved):
    fmt = WEIGHT_FORMATS.get(profile.get("weight_format"))
    result = {host: resolved[key] for host, key in fmt.digests} if fmt else {}
    if fmt and fmt.indexed:
        physical = resolved.get("indexed_weight_bytes")
        logical = resolved.get("logical_weight_bytes")
        copies = resolved.get("weight_replicas")
        if (type(logical) is not int or logical <= 0 or type(physical) is not int
                or not isinstance(copies, list) or (copies and not fmt.allow_replicas)):
            raise ValueError("Invalid indexed weight size or replica manifest")
        extra = 0
        seen = set()
        for item in copies:
            if (not isinstance(item, dict) or set(item) != {"tensor", "source", "copy", "bytes", "sha256"}
                    or not all(isinstance(item[k], str) and item[k] for k in ("tensor", "source", "copy", "sha256"))
                    or item["copy"] == item["source"] or (item["tensor"], item["copy"]) in seen
                    or type(item["bytes"]) is not int or not 0 < item["bytes"] <= logical
                    or not re.fullmatch("[0-9a-f]{64}", item["sha256"])):
                raise ValueError("Invalid weight replica evidence")
            seen.add((item["tensor"], item["copy"]))
            extra += item["bytes"]
        if logical + extra >= physical:  # Indexed files also contain safetensors headers.
            raise ValueError("Invalid indexed weight size")
        digest = hashlib.sha256(json.dumps(copies, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        result.update(logicalWeightBytes=logical, weightReplicaCount=len(copies),
                      weightReplicaBytes=extra, weightReplicasSha256=digest)
    return result


def verify_host(profile, resolved, resources):
    if profile.get("weight_format") and (
            "modelConfigSha256" not in resources or any(
                type(resources.get(key)) is not type(value) or resources[key] != value
                for key, value in host_evidence(profile, resolved).items())):
        raise ValueError("Host and container checkpoint descriptor mismatch")
    if indexed(profile) and (type(resources.get("weightBytes")) is not int
            or type(resolved.get("indexed_weight_bytes")) is not int or resolved["indexed_weight_bytes"] <= 0
            or resources["weightBytes"] != resolved["indexed_weight_bytes"]):
        raise ValueError("Host and container indexed weight size mismatch")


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
        if (variant != "default" or not isinstance(weight_format, str) or weight_format not in WEIGHT_FORMATS
                or (case["engine"], case["quantization"]) not in WEIGHT_FORMATS[weight_format].launches
                or not layers or (indexed(case) and not {"hidden_size", "text_model_type"} <= spec.keys())):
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
        for key in ("num_hidden_layers", "hidden_size"):
            if key in spec and (type(text.get(key)) is not int or text[key] != spec[key]):
                raise ValueError(f"Expected checkpoint {key}={spec[key]}")
        if weight_format in ("w8a8_mxfp8", "modelslim_w4a8"):
            nested = text.get("quantization_config") or {}
            if not isinstance(nested, dict):
                raise ValueError("Invalid text_config.quantization_config")
            if indexed(case):
                if any(q not in (None, "ascend", "modelslim") for q in (method, nested.get("quant_method"))):
                    raise ValueError("Expected a ModelSlim W4A8 checkpoint")
                result.update(ascend_checkpoint.mixed_w4a8(
                    model, text, allow_replicas=WEIGHT_FORMATS[weight_format].allow_replicas))
            else:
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
    return result


def verify(expected, actual):
    variant = expected.get("variant", "default")
    fmt = FORMATS[variant]
    weight_format = expected.get("weight_format")
    if weight_format:
        if (weight_format != actual.get("weight_format") or actual.get("quantization") != expected.get("quantization")
                or (weight_format == "deepseek_fp8" and actual.get("checkpoint_quantization") not in
                    ("fp8", "deepseek_v4_fp8"))
                or weight_format not in WEIGHT_FORMATS
                or any(not re.fullmatch("[0-9a-f]{64}", actual.get(key) or "")
                       for _, key in WEIGHT_FORMATS[weight_format].digests)):
            raise ValueError("Checkpoint weight_format mismatch")
    if actual.get("model_variant", "default") != variant:
        raise ValueError("Checkpoint variant mismatch")
    if fmt.validator and (actual.get("quantization") != fmt.quantization or not re.fullmatch(
            "[0-9a-f]{64}", actual.get("quantization_description_sha256", ""))):
        raise ValueError(f"{variant.upper()} checkpoint mismatch")
    if variant == "fp8" and (actual.get("checkpoint_quantization") != "fp8" or actual.get("quantization")):
        raise ValueError("FP8 checkpoint mismatch")
