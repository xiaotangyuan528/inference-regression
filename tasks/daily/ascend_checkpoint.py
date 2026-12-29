"""Validate ModelSlim checkpoints on the host and at the read-only Docker mount."""
import hashlib
import json
from pathlib import Path

from safetensor_files import read_header, unique_keys, verify_index


def modelslim(folder, profile, method, nested):
    """Only accept the main quantized tensors, never just a model/parent directory name."""
    root = Path(folder).resolve()
    desc = root / "quant_model_description.json"
    if (desc.resolve().parent != root or not desc.is_file()
            or not 0 < desc.stat().st_size <= 128 * 1024 * 1024):
        raise ValueError("需要模型目录内有效的 quant_model_description.json")
    allowed = {"w8a8_mxfp8": {"W8A8_MXFP8"}}[profile]
    if method not in (None, "ascend", "modelslim") or nested not in (None, "ascend", "modelslim"):
        raise ValueError(f"量化配置与 {profile} 不符，请检查 config.json")
    raw = desc.read_bytes()
    data = json.loads(raw)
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
    check_rotation(root, data)
    return hashlib.sha256(raw).hexdigest()


def check_rotation(root, data):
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
    return optional


def _metadata(root, name):
    path = root / name
    if path.resolve().parent != root or not path.is_file() or not 0 < path.stat().st_size <= 128 * 1024 * 1024:
        raise ValueError(f"缺少模型目录内有效的 {name}")
    raw = path.read_bytes()
    data = json.loads(raw, object_pairs_hook=unique_keys)
    if not isinstance(data, dict):
        raise ValueError(f"无效的 {name}")
    return data, hashlib.sha256(raw).hexdigest()


def _engram(text, modules, desc):
    """Only packed per-layer INT8 embeddings with matching scales are supported."""
    ids, rows = text.get("engram_layer_ids"), text.get("engram_num_embeddings")
    dim = text.get("engram_head_dim")
    if (not isinstance(ids, list) or not ids or not isinstance(rows, list) or len(rows) != len(ids)
            or any(type(i) is not int or not 0 <= i < text["num_hidden_layers"] for i in ids)
            or len(set(ids)) != len(ids) or any(type(n) is not int or n <= 0 for n in rows)
            or type(dim) is not int or dim <= 0 or not isinstance(modules, dict)
            or set(modules) != {f"layers.{i}.engram.embed" for i in ids}):
        raise ValueError("Engram 层和 embedding_storage.modules 不匹配")
    tensors = {}
    for layer, count in zip(ids, rows):
        key = f"layers.{layer}.engram.embed"
        spec = modules[key]
        group = spec.get("group_size") if isinstance(spec, dict) else None
        if (type(group) is not int or group <= 0 or dim % group
                or type(spec.get("axis")) is not int or spec["axis"] != 1
                or spec.get("format") != "int8_sym" or spec.get("layout") != "row_major"
                or desc.get(key + ".quant_type") != "INT8_SYM" or spec.get("scale_suffix") != "scale"):
            raise ValueError(f"{key} 需要 INT8_SYM 权重及分组缩放表")
        for suffix, dtype, cols in (("weight", "I8", dim), ("scale", "F8_E8M0", dim // group)):
            shape = spec.get(suffix + "_shape")
            if spec.get(suffix + "_dtype") != dtype or shape != [count, cols] or any(type(n) is not int for n in shape):
                raise ValueError(f"{key}.{suffix} 声明类型或形状不匹配")
            tensors[key + "." + suffix] = (dtype, [count, cols])
    return tensors


def _language_weights(text, desc):
    # The summary can say W8A8 even when every routed expert uses W4A8.
    # Exclude vision and draft layers from the required language layers.
    layers, experts = text["num_hidden_layers"], text.get("n_routed_experts")
    dense = text.get("first_k_dense_replace", 0)
    if (type(experts) is not int or experts <= 0 or type(dense) is not int or not 0 <= dense < layers
            or (layers - dense) * experts * 3 > len(desc)):
        raise ValueError("无效的 W4A8 专家数或真实层数")
    if text["model_type"] == "deepseek_v41_text":
        prefix, projections = "layers.{}.ffn", ("w1", "w2", "w3")
    else:
        prefix, projections = "model.language_model.layers.{}.mlp", ("gate_proj", "up_proj", "down_proj")
    for layer in range(layers):
        shared = prefix.format(layer)
        for part in projections:
            if layer < dense:
                if desc.get(f"{shared}.{part}.weight") != "W8A8_DYNAMIC":
                    raise ValueError(f"缺少第 {layer} 层 W8A8 稠密权重")
                continue
            for expert in range(experts):
                name = f"{shared}.experts.{expert}.{part}"
                for suffix in ("weight", "weight_scale", "weight_offset", "scale_bias"):
                    if desc.get(f"{name}.{suffix}") != "W4A8_DYNAMIC":
                        raise ValueError(f"缺少 W4A8 主模型专家张量 {name}.{suffix}")


def mixed_w4a8(folder, text, *, allow_replicas=False):
    """Validate the two reviewed ModelSlim layouts, including real tensor-to-shard bindings."""
    root = Path(folder).resolve()
    desc, desc_sha = _metadata(root, "quant_model_description.json")
    index, index_sha = _metadata(root, "quant_model_weights.safetensors.index.json")
    mapping = index.get("weight_map")
    if (not isinstance(mapping, dict) or not mapping
            or len(list(root.glob("*.safetensors.index.json"))) != 1):
        raise ValueError("需要唯一、完整的 ModelSlim 分片索引")
    if desc.get("model_quant_type") not in ("W4A8_DYNAMIC", "W8A8_DYNAMIC"):
        raise ValueError("需要 ModelSlim W4A8_DYNAMIC 混合量化描述")
    optional = check_rotation(root, desc)
    storage = optional.get("embedding_storage", {})
    tensors = {}
    if text["model_type"] == "deepseek_v41_text":
        if not isinstance(storage, dict) or type(storage.get("version")) is not int or storage["version"] != 2:
            raise ValueError("需要包含 Engram 的 ModelSlim embedding_storage v2 导出")
        tensors = _engram(text, storage.get("modules"), desc)
    elif text["model_type"] != "glm5_next_text" or storage:
        raise ValueError("未支持的 W4A8 语言模型布局")
    _language_weights(text, desc)
    # Engram uses a single quant_type entry per module. Other tensors are described by name.
    extras = {"model_quant_type", "group_size", "optional", "version", "is_rot_used", "metadata"}
    extras.update(key.removesuffix(".weight") + ".quant_type" for key in tensors if key.endswith(".weight"))
    declared = desc.keys() - extras
    if any(desc[key] not in ("FLOAT", "W4A8_DYNAMIC", "W8A8_DYNAMIC") for key in declared):
        raise ValueError("不支持的 W4A8 混合量化张量类型")
    indexed = declared | tensors.keys()
    if type(desc.get("is_rot_used", False)) is not bool:
        raise ValueError("无效的 ModelSlim is_rot_used 声明")
    if desc.get("is_rot_used"):
        indexed.add("rot.weight")
    if indexed != mapping.keys():
        raise ValueError("ModelSlim 量化描述与权重索引的张量不一致")
    size, headers_sha, logical, replicas = verify_index(root, mapping, tensors, desc, allow_replicas=allow_replicas)
    if "quarot" in optional:
        # The global rotation is a separate file, outside weight_map. Keep its
        # header in the evidence without counting it as indexed model bytes.
        rotation = optional["quarot"]["rotation_map"]["global_rotation"]
        _, header, sha = read_header(root / rotation)
        matrix = header.get("global_rotation", {})
        dim = text["hidden_size"]
        if (matrix.get("dtype") != "F32" or matrix.get("shape") != [dim, dim]
                or matrix.get("data_offsets") != [0, 4 * dim * dim]):
            raise ValueError("QuaRot 全局旋转矩阵与模型维度不符")
        headers_sha = hashlib.sha256(bytes.fromhex(headers_sha) + sha).hexdigest()
    return dict(quantization_description_sha256=desc_sha, weight_index_sha256=index_sha,
                weight_headers_sha256=headers_sha, indexed_weight_bytes=size,
                logical_weight_bytes=logical, weight_replicas=replicas)
