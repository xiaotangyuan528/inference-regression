"""CPU-only checks for the separate A2 model diagnostic."""
from contextlib import nullcontext, redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import a2_model_probe as probe
import a2_weights as weights


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.folder = self.root / "GLM-5.2-w4a8c8"
        self.folder.mkdir()
        self.write("config.json", {"model_type": "glm_moe_dsa", "num_hidden_layers": 78})
        self.write(weights.DESCRIPTION, {"moe": "W4A8_DYNAMIC", "other": "W8A8_DYNAMIC",
                                         "indexer": "INT8_DYNAMIC"})
        self.write("tokenizer.json", {"tokenizer": "fixture"})
        self.names = ["model-00001-of-00001.safetensors", "rot.safetensors"]
        self.write(weights.INDEX, {"weight_map": dict(zip(("a", "b"), self.names))})
        for key, name in zip(("a", "b"), self.names):
            header = json.dumps({key: {"data_offsets": [0, 2], "dtype": "I8", "shape": [2]}}).encode()
            (self.folder / name).write_bytes(len(header).to_bytes(8, "little") + header + b"ab")

    def write(self, name, data):
        (self.folder / name).write_text(json.dumps(data), encoding="utf-8")

    def test_public_style_mixed_weights_and_rotation_file(self):
        folder = weights.find_model("glm52", None, (self.root,))
        data = weights.checkpoint(folder, "glm52")
        self.assertEqual((data["layers"], data["indexedFiles"], data["numberedShards"]), (78, 2, 1))
        self.assertEqual(data["indexedBytes"], sum((folder / f).stat().st_size for f in self.names))
        self.assertEqual(len(data["metadataSHA256"]), 3)
        with self.assertRaises(ValueError):
            weights.checkpoint(folder, "flash4")

    def test_flash_nested_config_and_weight_variants(self):
        self.write("config.json", {"model_type": "glm5_next", "text_config": {"num_hidden_layers": 45}})
        self.assertEqual(weights.checkpoint(self.folder, "flash4")["tensorParallel"], 4)
        with self.assertRaises(ValueError):
            weights.checkpoint(self.folder, "flash8")
        self.write(weights.DESCRIPTION, {"a": "W8A8_DYNAMIC"})
        self.assertEqual(weights.checkpoint(self.folder, "flash8")["tensorParallel"], 8)
        with self.assertRaises(ValueError):
            weights.checkpoint(self.folder, "flash4")

    def test_reject_truncation_missing_or_external_shard(self):
        path = self.folder / self.names[1]
        path.write_bytes(path.read_bytes()[:-1])
        with self.assertRaises(ValueError):
            weights.checkpoint(self.folder, "glm52")
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            weights.checkpoint(self.folder, "glm52")
        for filename in ("../other.safetensors", "model-00001-of-00002.safetensors"):
            self.write(weights.INDEX, {"weight_map": {"a": filename}})
            with self.assertRaises(ValueError):
                weights.metadata(self.folder, "glm52")

    def test_incompatible_quantization_or_layer_count(self):
        for fmt in ("W4A8_MXFP8", "FP8", "W8A8", "FLOAT"):
            self.write(weights.DESCRIPTION, {"a": fmt})
            with self.assertRaises(ValueError):
                weights.metadata(self.folder, "glm52")
        self.write(weights.DESCRIPTION, {"a": "W4A8"})
        for override in ({"num_hidden_layers": 4}, {"quantization_config": {"quant_method": "fp8"}}):
            self.write("config.json", dict({"model_type": "glm_moe_dsa", "num_hidden_layers": 78}, **override))
            with self.assertRaises(ValueError):
                weights.metadata(self.folder, "glm52")

    def test_standalone_build_and_check_only(self):
        app = self.root / "probe.pyz"
        build = [sys.executable, str(ROOT / "scripts/build-a2-model-probe.py"), "--output", str(app)]
        subprocess.run(build, cwd=self.root, check=True, stdout=subprocess.PIPE)
        first = app.read_bytes()
        subprocess.run(build, cwd=self.root, check=True, stdout=subprocess.PIPE)
        self.assertEqual(app.read_bytes(), first)
        command = [sys.executable, "-I", str(app), "--model", str(self.folder), "--output", str(self.root)]
        result = subprocess.run(command, cwd=self.root, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(next(self.root.glob("a2-glm-*/probe.json")).read_bytes())
        self.assertEqual(report["status"], "checkpoint_checked")
        for field in ("engineReady", "dailyAcceptance", "cacheTested"):
            self.assertIs(report[field], False)
        (self.folder / self.names[0]).unlink()
        self.assertEqual(subprocess.run(command, cwd=self.root, capture_output=True).returncode, 2)

    def test_exit_codes_cannot_grant_daily_pass(self):
        for expected, answer in ((0, True), (1, False), (2, None)):
            target = self.root / str(expected)

            def fake_run(folder, archive, timeout, output, report):
                if answer is None:
                    raise TimeoutError("startup")
                report.update(answerCorrect=answer, engineReady=True)

            with patch.object(probe, "run", fake_run), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(probe.main(["--run", "--model", str(self.folder), "--output", str(target)]), expected)
            report = json.loads(next(target.glob("*/probe.json")).read_bytes())
            self.assertEqual(report["status"], ["passed", "failed", "incomplete"][expected])
            self.assertFalse(report["dailyAcceptance"] or report["cacheTested"])


class HostTests(unittest.TestCase):
    @patch.object(probe, "network", return_value=[])
    def test_commands_keep_model_and_cache_scope_separate(self, _):
        for profile, tp in (("glm52", 8), ("flash4", 4), ("flash8", 8)):
            args = probe.docker_args("/models/test", "probe", 51000, profile)
            self.assertIn(probe.IMAGE, args)
            self.assertIn("ASCEND_RT_VISIBLE_DEVICES=" + ",".join(map(str, range(tp))), args)
            self.assertEqual(args[args.index("--tensor-parallel-size") + 1], str(tp))
            self.assertIn("--enable-expert-parallel", args)
            self.assertIn("type=bind,source=/models/test,target=/models/probe,readonly", args)
            self.assertIn("--shm-size=32g", args)
            for flag in ("--privileged", "--kv-transfer-config", "--trust-remote-code"):
                self.assertNotIn(flag, args)
            if profile == "glm52":
                self.assertEqual(args[args.index("--kv-cache-dtype") + 1], "int8")
                self.assertEqual(json.loads(args[args.index("--attention-config") + 1]), {"indexer_kv_dtype": "bf16"})
                self.assertEqual(args[args.index("--block-size") + 1], "128")
                self.assertEqual(args[args.index("--gpu-memory-utilization") + 1], "0.91")
                self.assertIn(probe.GLM52_ENTRY, args)
            else:
                self.assertNotIn("--attention-config", args)
                self.assertNotIn(probe.GLM52_ENTRY, args)

    def test_answer_ignores_format_and_reasoning_but_requires_values(self):
        raw = json.dumps(probe.EXPECTED, ensure_ascii=False)
        self.assertTrue(probe.answer_ok("<think>text</think>\n" + "\x60\x60\x60json\n" + raw + "\n\x60\x60\x60"))
        for text in (None, "错误 " + raw, raw.replace("7220", "7221"),
                     raw.replace("7220", "7220.0"), raw[:-1] + ', "合计": 7220}'):
            self.assertFalse(probe.answer_ok(text))

    def test_refuse_busy_or_unhealthy_cards(self):
        info = "".join(f"| {n} 910B3 | OK |\n| 0 | 0/0 3400 / 65536 |\n"
                       f"| No running processes found in NPU {n} |\n" for n in range(8))
        with patch.object(probe.platform, "system", return_value="Linux"), \
                patch.object(probe.platform, "machine", return_value="aarch64"), \
                patch.object(Path, "is_char_device", return_value=True), \
                patch.object(Path, "is_dir", return_value=True), \
                patch.object(subprocess, "check_output", return_value=info) as smi:
            self.assertEqual(len(probe.device_check("glm52")), 8)
            for bad in (info.replace("NPU 7", "NPU 9"), info.replace("7 910B3 | OK", "7 910B3 | Fault"),
                        info.replace("3400", "53000")):
                smi.return_value = bad
                with self.assertRaises(ValueError):
                    probe.device_check("glm52")

    @unittest.skipUnless(os.name == "posix", "requires Linux flock")
    def test_shared_card_lock_with_daily(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(probe, "device_check"):
            with probe.hold_cards(Path(tmp), "glm52"):
                with self.assertRaises(ValueError):
                    with probe.hold_cards(Path(tmp), "flash4"):
                        self.fail("overlap")
            with probe.hold_cards(Path(tmp), "flash4"):
                pass

    def test_stop_is_restricted_to_one_label_and_full_id(self):
        proc = Mock()
        with patch.object(subprocess, "check_output", return_value="e" * 64) as ids, \
                patch.object(subprocess, "run") as stop:
            probe.stop_owned(proc, "abc")
            self.assertIn("label=kvclient.a2.probe=abc", ids.call_args[0][0])
            self.assertEqual(stop.call_args[0][0][-1], "e" * 64)
            ids.return_value = "a" * 64 + "\n" + "b" * 64
            with self.assertRaises(ValueError):
                probe.stop_owned(proc, "abc")
            self.assertEqual(stop.call_count, 1)


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name).resolve()
        self.bundle = self.output / "bundle"
        (self.bundle / "python/mooncake").mkdir(parents=True)
        for name in ("mooncake_master", "kv_ns_size_tool"):
            (self.bundle / name).write_bytes(b"fixture")
            (self.bundle / name).chmod(0o700)
        (self.bundle / "kvclient-commit.txt").write_text(probe.reference.KV_VERSION)
        (self.bundle / "mooncake-commit.txt").write_text("a" * 40)
        self.work = self.output / "reference"
        self.log = self.output / "engine.log"
        self.log.write_bytes(b"unrelated warmup PR23_WIRE\tget\told\n")
        self.prepared = probe.reference.configure(self.bundle, self.work, 16001, 16002, probe.GLM52_ENTRY)
        self.obj = self.work / "fake-store" / "this-run.bin"

    def test_reject_wrong_bundle(self):
        self.assertEqual(probe.reference.validate_bundle(self.bundle)["mooncake"], "a" * 40)
        (self.bundle / "kvclient-commit.txt").write_text("b" * 40)
        with self.assertRaises(ValueError):
            probe.reference.validate_bundle(self.bundle)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            probe.main(["--profile", "flash4", "--bundle", str(self.bundle)])

    def test_health_and_engine_share_the_same_port(self):
        for modes in ({}, {"bundle": str(self.bundle)}):
            report = {"profile": "glm52", **modes}
            output = self.output / ("with-cache" if modes else "bare")
            output.mkdir()
            with patch.object(probe, "device_check"), patch.object(probe, "network", return_value=[]), \
                    patch.object(probe.images, "image_metadata"), \
                    patch.object(probe, "hold_cards", return_value=nullcontext({})), \
                    patch.object(subprocess, "Popen"), patch.object(probe, "stop_owned"), \
                    patch.object(probe, "probe_api") as api:
                probe.run("/weights", self.output, 5, output, report)
            args = report["command"]
            self.assertEqual(api.call_args[0][2], int(args[args.index("--port") + 1]))
            self.assertEqual(api.call_args[0][1], args[args.index("--served-model-name") + 1])
            if modes:
                start = args.index("/probe/start.sh")
                self.assertEqual(len({report["port"], int(args[start + 1]), int(args[start + 2])}), 3)

    @patch.object(probe, "network", return_value=[])
    def test_reference_layout_matches_engine(self, _):
        args = probe.docker_args("/weights", "name", 16000, "glm52", self.prepared)
        self.assertIn("bash", args)
        self.assertNotIn("--privileged", args)
        self.assertIn(f"type=bind,source={self.bundle},target=/bundle,readonly", args)
        self.assertIn("tenant-a:7237632", (self.work / "start.sh").read_text())
        config = json.loads((self.work / "mooncake.json").read_bytes())
        self.assertEqual(config["global_segment_size"], 0)
        self.assertEqual(config["master_server_address"], "127.0.0.1:16001")
        self.assertEqual(config["metadata_server"], "http://127.0.0.1:16002/metadata")
        transfer = json.loads(args[args.index("--kv-transfer-config") + 1])
        self.assertEqual(transfer["kv_connector"], "AscendStoreConnector")
        self.assertTrue(transfer["kv_connector_extra_config"]["use_layerwise"])
        kv = dict(line.split("=", 1) for line in (self.work / "kvclient.conf").read_text().splitlines())
        self.assertEqual(kv["model.vllm.use_layerwise"], "true")
        self.assertEqual(kv["model.indexer_dtype"], "bf16")
        self.assertEqual(kv["model.kv_dtype"], "c8")
        self.assertEqual(kv["model.block_size"], args[args.index("--block-size") + 1])
        self.assertEqual(kv["model.tp_size"], args[args.index("--tensor-parallel-size") + 1])
        self.assertEqual(kv["transport.fake_backend.complete_immediately"], "false")
        if sys.platform == "linux":
            subprocess.run(["bash", "-n", str(self.work / "start.sh")], check=True)

    def write_object(self, size=7_237_632):
        with self.obj.open("wb") as stream:
            stream.truncate(size)

    @patch.object(probe.reference.time, "sleep", return_value=None)
    def test_invalid_object_or_unsuccessful_reset(self, _):
        post = Mock(return_value={"success": False})
        for size, count in ((1024, 0), (7_237_632, 15)):
            self.obj.unlink(missing_ok=True)
            with self.assertRaises(ValueError):
                probe.reference.check_cache(self.output, {}, post, lambda _: self.write_object(size))
            self.assertEqual(post.call_count, count)

    @unittest.skipUnless(sys.platform == "linux", "requires Linux inotify")
    @patch.object(probe.reference.time, "sleep", return_value=None)
    def test_require_new_file_read_and_current_log(self, _):
        for read, wire in ((True, False), (False, True)):
            self.obj.unlink(missing_ok=True)

            def infer(stage):
                if stage == "first":
                    self.write_object()
                if stage == "second" and read:
                    with self.obj.open("rb") as stream:
                        stream.read(1)
                if stage == "second" and wire:
                    with self.log.open("ab") as stream:
                        stream.write(b"PR23_WIRE\tget\tfixture\n")
                return True

            report = {}
            with self.assertRaisesRegex(ValueError, "回读证据不全"):
                probe.reference.check_cache(self.output, report, lambda *_: {"success": True}, infer)
            self.assertFalse(report.get("externalReadObserved"))

    @unittest.skipUnless(sys.platform == "linux", "requires Linux inotify")
    def test_http_round_trip_and_file_events(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from threading import Thread
        test = self
        requests = []

        class Server(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send_json(self, obj):
                data = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.send_json({"data": [{"id": "fixture"}]} if self.path == "/v1/models" else {})

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, data))
                if self.path == "/reset_prefix_cache":
                    return self.send_json({"success": True})
                if len(requests) == 1:
                    test.write_object()
                else:
                    with test.obj.open("rb") as stream:
                        stream.read(1)
                    with test.log.open("ab") as stream:
                        stream.write(b"PR23_WIRE\tget\ttest\n")
                choice = {"finish_reason": "stop", "message": {"content": json.dumps(probe.EXPECTED)}}
                self.send_json({"model": data["model"], "choices": [choice]})

        report = {"bundle": str(self.bundle), "dailyAcceptance": False, "engineRestarted": False}
        with HTTPServer(("127.0.0.1", 0), Server) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                proc = Mock()
                proc.poll.return_value = None
                with self.assertRaises(ValueError):
                    probe.probe_api(proc, "other", server.server_port, 8, {}, self.output)
                probe.probe_api(proc, "fixture", server.server_port, 8, report, self.output)
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual([p for p, _ in requests], ["/v1/chat/completions", "/reset_prefix_cache", "/v1/chat/completions"])
        self.assertEqual(requests[0], requests[-1])
        self.assertEqual(report["readObjects"], [self.obj.name])
        self.assertEqual(report["wireReads"], 1)
        self.assertTrue(report["prefixReset"] and report["externalReadObserved"] and report["answerCorrect"])
        self.assertFalse(report["dailyAcceptance"] or report["engineRestarted"])


if __name__ == "__main__":
    unittest.main()
