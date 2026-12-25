"""Validate a ModelSlim W8A8 checkpoint on the host and at the read-only Docker mount."""
import hashlib
import json
from pathlib import Path


def modelslim(folder, profile, method, nested):
    """Only accept the main quantized tensors, never just a model/parent directory name."""
    root = Path(folder).resolve()
    desc = root / "quant_model_description.json"
    if (desc.resolve().parent != root or not desc.is_file()
            or not 0 < desc.stat().st_size <= 128 * 1024 * 1024):
        raise ValueError("需要模型目录内有效的 quant_model_description.json")
    allowed = {"w8a8_mxfp8": {"W8A8_MXFP8"}, "modelslim": {"W8A8", "W8A8_DYNAMIC"}}[profile]
    if method not in (None, "ascend", "modelslim") or nested not in (None, "ascend", "modelslim"):
        raise ValueError(f"量化配置与 {profile} 不符，请检查 config.json")
    raw = desc.read_bytes()
    data = json.loads(raw)
    # Both GLM W8A8 and W8A8C8 exports declare W8A8_DYNAMIC for the weights.
    # A separate attention KV scheme is not part of the plain W8A8 profile.
    if profile == "modelslim" and isinstance(data, dict) and any(
            key.endswith(".self_attn.quant_type") and value in ("INT8_DYNAMIC", "INT8")
            for key, value in data.items()):
        raise ValueError("发现 INT8 KV 缓存量化标记（C8），当前配置需要普通 W8A8 权重")
    if not isinstance(data, dict) or data.get("model_quant_type") not in allowed:
        raise ValueError(f"quant_model_description.json 中的 model_quant_type 与 {profile} 不符")
    weights = [v for k, v in data.items() if k.endswith(".weight")]
    if (not any(isinstance(v, str) and v in allowed for v in weights)
            or any(not isinstance(v, str) or v not in allowed | {"FLOAT"} for v in weights)):
        raise ValueError(f"缺少 {profile} 权重或量化类型混用")
    return hashlib.sha256(raw).hexdigest()


def w8a8(folder, case, config, method):
    root = Path(folder).resolve()
    layers = case["checkpoint"]["num_hidden_layers"]
    if (case.get("quantization") != "ascend" or method not in (None, "ascend")
            or config.get("num_hidden_layers") != layers):
        raise ValueError(f"需要 {layers} 层昇腾 W8A8 主模型，请核对权重目录，不能使用 FP8 或草稿模型")
    desc = root / "quant_model_description.json"
    if desc.resolve().parent != root or not desc.is_file():
        raise ValueError("W8A8 权重目录缺少有效的 quant_model_description.json")
    raw = desc.read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("W8A8 量化描述无效")
    kinds = {v.upper() for k, v in data.items() if isinstance(v, str) and k != "version"}
    allowed = {"W8A8", "W8A8_DYNAMIC"}
    if (data.get("model_quant_type") not in allowed or kinds - allowed - {"FLOAT"}
            or not any(k.endswith(".weight") and isinstance(v, str) and v in allowed for k, v in data.items())):
        raise ValueError("需要昇腾 W8A8 权重，不支持 W8A8C8、MXFP8 或混合量化目录")
    # The public QuaRot export names an optional rotation file. Verify it when declared.
    optional = data.get("optional", {})
    if not isinstance(optional, dict):
        raise ValueError("量化描述 optional 无效")
    if "quarot" in optional:
        try:
            file = optional["quarot"]["rotation_map"]["global_rotation"]
            if not isinstance(file, str) or Path(file).is_absolute() or ".." in Path(file).parts:
                raise ValueError("QuaRot 旋转文件路径无效")
            path = root / file
            if root not in path.resolve().parents or not path.is_file() or not path.stat().st_size:
                raise ValueError(f"缺少 QuaRot 旋转文件 {file}")
        except (KeyError, TypeError):
            raise ValueError("QuaRot rotation_map 无效") from None
    return hashlib.sha256(raw).hexdigest()
