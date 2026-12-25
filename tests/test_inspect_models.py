"""The offline model inventory must never call an engine or change the active suite."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/daily"))
import inspect_models as models


def write_json(folder, name, data):
    (folder / name).write_text(json.dumps(data), encoding="utf8")


def shard(path):
    header = json.dumps({"x": {"dtype": "U8", "shape": [2], "data_offsets": [0, 2]}}).encode()
    path.write_bytes(len(header).to_bytes(8, "little") + header + b"xx")


def fixture(folder, cfg, quant=None):
    folder.mkdir(parents=True)
    write_json(folder, "config.json", cfg)
    if quant:
        write_json(folder, "quant_model_description.json", {"model_quant_type": quant, "x.weight": quant})
    write_json(folder, "tokenizer.json", {"version": "1.0"})
    shard(folder / "model.safetensors")
    return folder


class ModelInventory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ds = fixture(self.root / "DeepSeek-V4.1-Flash/deepseek-ai/DeepSeek-V4___1-Flash", {
            "model_type": "deepseek_v41", "text_config": {"model_type": "deepseek_v41_text",
                "num_hidden_layers": 40, "hidden_size": 5120, "quantization_config": {"quant_method": "fp8"}}})
        self.mm = fixture(self.root / "MiniMax-M2.7-w8a8-QuaRot",
                          {"model_type": "minimax_m2", "num_hidden_layers": 62}, "W8A8")
        self.flash = fixture(self.root / "GLM-5.3-Flash-w8a8-mxfp8", {
            "model_type": "glm5_next", "text_config": {"model_type": "glm5_next_text",
                "num_hidden_layers": 45, "hidden_size": 4096}}, "W8A8_MXFP8")
        self.full = fixture(self.root / "GLM-5.3-w8a8", {
            "model_type": "glm_moe_dsa", "num_hidden_layers": 78, "hidden_size": 6144}, "W8A8_DYNAMIC")
        self.cfg = models.configuration("a5", model_root="/home/models")
        for row in self.cfg["cases"].values():
            row["model"] = str(self.root / Path(row["model"]).name)
        if sys.platform == "win32":
            # A Windows temporary path has a drive colon, invalid in a Linux Docker bind mount.
            mount = patch.object(models.preflight, "mount_dir", side_effect=Path)
            mount.start()
            self.addCleanup(mount.stop)

    def check(self, rc, scan_count=None):
        with redirect_stdout(io.StringIO()) as output, \
                patch.object(models, "inspect_folder", wraps=models.inspect_folder) as scan, \
                patch("subprocess.run", side_effect=AssertionError("unexpected external command")), \
                patch("socket.create_connection", side_effect=AssertionError("unexpected connection")):
            actual = models.inspect(self.cfg)
        self.assertEqual(actual, rc, output.getvalue())
        if scan_count is not None:
            self.assertEqual(scan.call_count, scan_count)
        return output.getvalue()

    def test_disabled_cases_and_distinct_models(self):
        self.assertEqual(self.cfg["enabled_cases"], ["TC-02"])
        result = self.check(0, 4)
        self.assertIn("MODEL_CHECK=ready CASES=5/5 MODELS=4", result)
        self.assertEqual(self.cfg["enabled_cases"], ["TC-02"])
        self.assertEqual(result.count(str(self.ds.resolve())), 2)

    def test_wrong_flash_and_corrupt_nonempty_shard_do_not_stop_siblings(self):
        write_json(self.flash, "config.json", {"model_type": "glm_moe_dsa"})
        (self.ds / "model.safetensors").write_bytes(b"incomplete")
        result = self.check(2)
        for case in ["TC-01", "TC-03", "TC-04"]:
            self.assertIn(case + " MODEL=incomplete", result)
        for case in ["TC-02", "TC-05"]:
            self.assertIn(case + " MODEL=ready", result)
        self.assertIn("model.safetensors", result)

    def test_c8_even_if_primary_weight_type_is_the_same(self):
        desc = {"model_quant_type": "W8A8_DYNAMIC", "x.weight": "W8A8_DYNAMIC",
                "model.layers.3.self_attn.indexer.quant_type": "INT8_DYNAMIC"}
        write_json(self.full, "quant_model_description.json", desc)
        self.check(0)  # An indexer marker alone does not mean KV cache quantization.
        desc["model.layers.3.self_attn.quant_type"] = "INT8_DYNAMIC"
        write_json(self.full, "quant_model_description.json", desc)
        self.assertIn("INT8 KV", self.check(2))
        self.full.rename(self.root / "GLM-5.3-w8a8c8")
        result = self.check(2)
        self.assertIn("INT8 KV", result)
        self.assertIn("TC-05 MODEL=incomplete", result)

    def test_missing_file_and_inconsistent_numbered_index(self):
        name = "quant_model_weights-00001-of-00002.safetensors"
        mapping = {"x": name, "aux": "rot.safetensors"}
        shard(self.full / name)
        write_json(self.full, "quant_model_weights.safetensors.index.json", {"weight_map": mapping})
        self.assertIn("rot.safetensors", self.check(2))
        shard(self.full / "rot.safetensors")
        self.assertIn("不连续", self.check(2))
        mapping["y"] = name.replace("00001", "00002")
        shard(self.full / mapping["y"])
        write_json(self.full, "quant_model_weights.safetensors.index.json", {"weight_map": mapping})
        self.assertIn("文件=3", self.check(0))

    def test_site_override_is_exact_and_does_not_change_selection(self):
        p = self.root / "nightly.json"
        write_json(self.root, "nightly.json", {"environment": "a5", "models": {"GLM-5.3": "/site/glm"},
                   "enabled_cases": ["TC-03"], "test_root": "/ignored", "mode": "dsh"})
        cfg = models.configuration("a5", site=p)
        self.assertEqual(cfg["cases"]["TC-05"]["model"], "/site/glm")
        self.assertEqual(cfg["enabled_cases"], ["TC-02"])
        self.assertEqual(cfg["mode"], "script")
        with self.assertRaises(ValueError):
            models.configuration("a2", site=p)

    def test_tokenizer_and_corrupt_configuration(self):
        (self.mm / "tokenizer.json").unlink()
        self.cfg["errors"]["TC-03"] = "broken profile"
        result = self.check(2)
        self.assertIn("tokenizer.json", result)
        self.assertIn("TC-03 MODEL=incomplete broken profile", result)
        self.assertIn("TC-04 MODEL=ready", result)
