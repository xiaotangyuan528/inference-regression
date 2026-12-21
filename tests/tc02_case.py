"""Exercise the named daily case without importing vLLM or requiring an NPU."""
import json
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tasks/daily"))
import case_config
import case_probe
import w8a8_fixture


class TC02(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        w8a8_fixture.metadata(self.root)
        self.cards = "0,1,2,3,4,5,6,7"
        self.profile = case_config.resolve("TC-02", self.root.as_posix(), self.cards)

    def test_devices_and_engine_arguments(self):
        self.assertEqual(self.profile["visible_devices"], self.cards.split(","))
        self.assertTrue(self.profile["layerwise"])
        args = case_config.engine_args(self.profile)
        self.assertEqual(args[args.index("--tensor-parallel-size") + 1], "8")
        for bad in ("0", "0,1,2,3,4,5,6,6", "0,1,2,3,4,5,6,07"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                case_config.resolve("TC-02", str(self.root), bad)

    def test_fp8_variant_uses_checkpoint_quantization(self):
        self.assertIn("--quantization", case_config.engine_args(self.profile))
        with self.assertRaisesRegex(ValueError, "checkpoint configured for FP8"):
            case_config.resolve("TC-02", str(self.root), self.cards, variant="fp8")
        (self.root / "config.json").write_text(json.dumps({
            "model_type": "minimax_m2", "quantization_config": {"quant_method": "fp8"},
        }), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "W8A8"):
            case_config.resolve("TC-02", str(self.root), self.cards)
        profile = case_config.resolve("TC-02", str(self.root), self.cards, variant="fp8")
        self.assertEqual(profile["checkpoint_quantization"], "fp8")
        self.assertNotIn("--quantization", case_config.engine_args(profile))
        self.assertTrue(profile["layerwise"])

    def test_requires_explicit_docker_devices_and_matching_visibility(self):
        with self.assertRaisesRegex(ValueError, "Docker-visible"):
            case_config.resolve("TC-02", str(self.root), "auto", visible_count=8)
        for count in (0, 7, 9):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "runtime sees"):
                case_config.resolve("TC-02", str(self.root), self.cards, visible_count=count)

    def test_missing_metrics_and_wrong_answer_are_distinct(self):
        checks, missing = case_probe.evaluate(
            "readback", "Not Shanghai", ["Shanghai"], {}, ["entry.bin"], ["entry.bin"], "", self.root
        )
        self.assertFalse(checks["answer_correct"])
        self.assertFalse(checks["external_hit"])
        self.assertIn(case_probe.READ[0], missing)

    def test_detects_reset_and_rank_deltas(self):
        before = case_probe.counters('ucm:load_bytes_total{rank="0"} 10')
        after = case_probe.counters('ucm:load_bytes_total{rank="0"} 12\nucm:load_bytes_total{rank="1"} 3')
        self.assertEqual(case_probe.difference(before, after)["ucm:load_bytes_total"], 5)
        with self.assertRaises(case_probe.Incomplete):
            case_probe.difference(after, before)

    def test_readback_without_access_is_not_success(self):
        self.exercise_replay(False)

    def test_write_and_readback_replay_with_distinct_valid_answers(self):
        self.exercise_replay(True)

    def test_collector_failure_retains_answer_without_a_passing_report(self):
        self.exercise_replay("overflow")

    def exercise_replay(self, access):
        cache = self.root / "cache"
        cache.mkdir()
        phase, sent = {"name": "write", "answered": False}, []
        logs = (
            f"Init UCMLayerWiseConnector.\nSet AsuStore::TransProviderBackend to fake.\n"
            f"Set AsuStore::FakeBackendPath to {cache}.\n"
        )
        for name in ("write-engine", "readback-engine"):
            (self.root / f"{name}.log").write_text(logs, encoding="utf-8")

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self, body):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body.encode())

            def do_GET(self):
                names = case_probe.WRITE if phase["name"] == "write" else case_probe.READ
                self.respond("\n".join(f"{name} {int(phase['answered'])}" for name in names)
                             if self.path == "/metrics" else "ok")

            def do_POST(self):
                sent.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                phase["answered"] = True
                write = phase["name"] == "write"
                if write:
                    (cache / "entry.bin").write_bytes(b"fake cache")
                answer = "Shanghai." if write else "The workshop takes place in Shanghai"
                self.respond(json.dumps({"choices": [{"message": {"content": answer}}]}))

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            for name in ("write", "readback"):
                phase.update(name=name, answered=False)
                out = self.root / name
                out.mkdir()
                with patch.object(case_probe.evidence, "FileReads") as watcher:
                    watcher.return_value.collect.return_value = ["entry.bin"] if name == "readback" and access else []
                    if name == "readback" and access == "overflow":
                        watcher.return_value.collect.side_effect = OSError("FAKE read event queue overflow")
                        with self.assertRaisesRegex(OSError, "overflow"):
                            case_probe.run(self.profile, out, cache, self.root,
                                           f"http://127.0.0.1:{server.server_port}")
                        watcher.return_value.close.assert_called_once()
                        reply = json.loads((out / "response-1.json").read_text())
                        self.assertIn("Shanghai", reply["choices"][0]["message"]["content"])
                        self.assertFalse((out / "test-report.json").exists())
                        return
                    if name == "readback" and not access:
                        with (patch.object(case_probe.time, "sleep", side_effect=case_probe.Incomplete("await evidence")),
                              self.assertRaisesRegex(case_probe.Incomplete, "await evidence")):
                            case_probe.run(self.profile, out, cache, self.root,
                                           f"http://127.0.0.1:{server.server_port}")
                        self.assertFalse((out / "test-report.json").exists())
                        return
                    self.assertEqual(case_probe.run(
                        self.profile, out, cache, self.root, f"http://127.0.0.1:{server.server_port}"
                    ), 0)
                    watcher.assert_called_once_with(cache, {"entry.bin"} if name == "readback" else set())
                report = json.loads((out / "test-report.json").read_text(encoding="utf-8"))
                self.assertEqual(report["case_id"], "TC-02")
            self.assertEqual(sent[0], sent[1])
        finally:
            server.shutdown()
            worker.join()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
