"""Read only the model index and safetensors headers before allocating an A2."""
import hashlib
import json
from pathlib import Path
import re

from safetensor_files import check_numbered_shards, checked_size

ROOTS = ("/mnt/model", "/data/models", "/models", "/mnt/euleros-home/zsx/models")
PROFILES = {
    "glm52": ("GLM-5.2-w4a8c8", "glm_moe_dsa", 78, "W4A8", 8),
    "flash4": ("GLM-5.3-Flash-w4a8", "glm5_next", 45, "W4A8", 4),
    "flash8": ("GLM-5.3-Flash-w8a8", "glm5_next", 45, "W8A8", 8),
}
INDEX = "quant_model_weights.safetensors.index.json"
DESCRIPTION = "quant_model_description.json"


def find_model(profile, folder, roots=ROOTS):
    if folder:
        return Path(folder).expanduser().resolve(strict=True)
    model = PROFILES[profile][0]
    candidates = {p.resolve() for root in roots for p in (Path(root) / model, Path(root) / "Eco-Tech" / model)
                  if (p / "config.json").is_file()}
    if len(candidates) != 1:
        raise ValueError(f"找到 {len(candidates)} 份 {model}，请用 --model 指定包含 config.json 的目录")
    return candidates.pop()


def metadata(folder, profile):
    if any(c in str(folder)[len(folder.drive):] for c in ",:\n\r"):
        raise ValueError("模型挂载路径含不支持的字符")
    _, expected_type, layers, quant, _ = PROFILES[profile]
    hashes = {}

    def load(filename):
        path = folder / filename
        if path.resolve().parent != folder or not path.is_file():
            raise ValueError(f"缺少模型目录内的 {filename}")
        raw = path.read_bytes()
        hashes[filename] = hashlib.sha256(raw).hexdigest()
        return json.loads(raw)

    config = load("config.json")
    if not isinstance(config, dict) or config.get("model_type") != expected_type:
        raise ValueError(f"{profile} 需要 model_type={expected_type}")
    text = config.get("text_config") or config
    if not isinstance(text, dict) or text.get("num_hidden_layers") != layers:
        raise ValueError(f"{profile} 需要 {layers} 层真实权重")
    for cfg in (config, text):
        q = cfg.get("quantization_config") or {}
        if not isinstance(q, dict) or "fp8" in str(q.get("quant_method", "")).lower():
            raise ValueError("模型配置与 A2 ModelSlim 量化方案不匹配")
    desc = load(DESCRIPTION)
    if not isinstance(desc, dict):
        raise ValueError("无效的 ModelSlim 量化描述")
    kinds = sorted({v.upper() for v in desc.values()
                    if isinstance(v, str) and re.match(r"(?i)^(W\d+A|.*FP8)", v)})
    if (any("FP8" in k or not k.startswith(("W4A8", "W8A8")) for k in kinds)
            or not any(k.startswith(quant) for k in kinds)
            or (quant == "W8A8" and any(k.startswith("W4A8") for k in kinds))):
        raise ValueError(f"当前 A2 方案需要 {quant}，检测到 {kinds[:6]}，不能直接使用 950 MXFP8")
    index = load(INDEX)
    mapping = index.get("weight_map") if isinstance(index, dict) else None
    if not isinstance(mapping, dict) or not mapping or not all(
            isinstance(name, str) and name.endswith(".safetensors") for name in mapping.values()):
        raise ValueError("无效的权重分片索引")
    # Some exports reference rot.safetensors in addition to the numbered shards.
    files = sorted(set(mapping.values()))
    if any(Path(n).is_absolute() or ".." in Path(n).parts or folder not in (folder / n).resolve().parents
           for n in files):
        raise ValueError("权重索引引用模型目录以外的文件")
    check_numbered_shards(files)
    return dict(model=str(folder), modelType=expected_type, layers=layers, quantization=kinds,
                tensorParallel=PROFILES[profile][4], metadataSHA256=hashes), files


def checkpoint(folder, profile):
    details, files = metadata(folder, profile)
    tokenizer = folder / "tokenizer.json"
    if not tokenizer.is_file() or tokenizer.resolve().parent != folder or not tokenizer.stat().st_size:
        raise ValueError("缺少本地 tokenizer.json")
    print(f"核对 {len(files)} 个索引引用的文件及文件头", flush=True)
    return dict(details, indexedBytes=sum(checked_size(folder / n) for n in files),
                indexedFiles=len(files), numberedShards=sum(bool(re.search(r"-\d+-of-\d+\.safetensors$", n))
                                                           for n in files))
