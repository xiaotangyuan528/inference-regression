"""Tiny ModelSlim metadata and safetensors containers, without model data."""
import json


def metadata(folder):
    (folder / "config.json").write_text(json.dumps({"model_type": "minimax_m2", "num_hidden_layers": 62}))
    desc = {"model_quant_type": "W8A8_DYNAMIC", "model.layers.0.self_attn.q_proj.weight": "W8A8_DYNAMIC",
            "model.norm.weight": "FLOAT", "version": "1.0.0", "metadata": {}, "group_size": 0,
            "optional": {"quarot": {"rotation_map": {"global_rotation": "optional/quarot.safetensors"}}}}
    (folder / "quant_model_description.json").write_text(json.dumps(desc))
    (folder / "optional").mkdir(exist_ok=True)
    (folder / "optional/quarot.safetensors").write_bytes(shard())


def shard():
    header = json.dumps({"w": {"dtype": "I8", "shape": [7], "data_offsets": [0, 7]}}).encode()
    return len(header).to_bytes(8, "little") + header + b"fixture"


def write_model(folder):
    metadata(folder)
    (folder / "tokenizer.json").write_text("{}")
    (folder / "quant_model_weights.safetensors.index.json").write_text(json.dumps({
        "weight_map": {"a": "1.safetensors", "b": "2.safetensors", "c": "1.safetensors"}}))
    for name in ("1.safetensors", "2.safetensors"):
        (folder / name).write_bytes(shard())
