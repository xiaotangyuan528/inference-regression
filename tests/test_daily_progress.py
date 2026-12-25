"""Offline checks for slow healthy loads, terminal failures and safe reporting."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import progress
import engine_health as engine


class Health(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.index = root / "batch.example" / "TC-02"
        self.index.parent.mkdir()
        self.run = root / "daily.0123ABcd" / ("b" * 36)
        (self.run / "output").mkdir(parents=True)
        self.index.write_text(str(self.run.parent))
        (self.run.parent / "run-id").write_text(self.run.name)
        (self.run.parent / "mode").write_text("script")
        self.log = self.run / "output/write-engine.log"

    def test_carriage_returns_two_engines_non_secret_heartbeat(self):
        text = ("secret-token\nLoading safetensors checkpoint shards:  0% Completed | 0/125 [0s]\r"
                "Loading safetensors checkpoint shards: 12% Completed | 15/125 [03:30<26:30, 14.46s/it]")
        self.log.write_text(text)
        for phase, log in (("start", "write-engine"), ("restart", "readback-engine"),
                           ("restart_2", "readback-engine_2"), ("start_2", "write-engine_2")):
            (self.run / "state.json").write_text(json.dumps(dict(steps={
                phase: dict(state="running", startedAt="2026-01-01T00:00:00.000Z")})))
            now = 1767225600 + 1546
            (self.run / "output" / (log + ".log")).write_text(text)
            with patch("time.time", return_value=now):
                label, detail = progress.snapshot(self.index, "script", 2000)
                self.assertEqual(label, phase)
                self.assertIn("1546s", detail)
                self.assertIn(log + ".log", detail)
                self.assertIn("15/125", detail)
                self.assertNotIn("secret-token", detail)
        captured = io.StringIO()
        with redirect_stdout(captured), progress.monitor("TC-02", self.index, "script", interval=0.02, poll=0.005):
            until = time.monotonic() + 2
            while captured.getvalue().count("15/125") < 2 and time.monotonic() < until:
                time.sleep(0.01)
        self.assertGreaterEqual(captured.getvalue().count("15/125"), 2)
        self.assertNotIn("secret-token", captured.getvalue())

    def test_independent_session_and_wrong_mode_are_ignored(self):
        self.assertIsNone(progress.identify(self.index, "dsh"))
        self.index.write_text(str(self.run.parent.parent.parent / self.run.parent.name))
        self.assertIsNone(progress.identify(self.index, "script"))
        self.assertEqual(progress.snapshot(self.index, "script", 3)[0], "docker")

    def test_failed_start_appears_once_and_skipped_steps_have_no_duration(self):
        self.log.write_text("Error private-token\nRuntimeError: NPU out of memory. Tried to allocate ...")
        step = dict(state="incomplete", startedAt="2026-01-01T00:00:00Z", endedAt="2026-01-01T00:01:01.001Z")
        report = progress.details(self.run, "start", {"start": step, "write": dict(step, state="skipped")})
        self.assertEqual(report["stepDurationsSeconds"], {"start": 61.001})
        self.assertEqual(report["failure"]["code"], "device-oom")
        self.assertNotIn("private-token", json.dumps(report))
        self.assertNotIn("failure", progress.details(self.run, "passed", {}))
        self.assertNotIn("failure", progress.details(self.run, "restart", {}))

    def test_failure_in_large_log_and_split_line(self):
        self.log.write_bytes(b"x" * (engine.BLOCK - 29) + b"\nAvailable KV cache memory: -1.48 GiB\n"
                             b"ValueError: No available memory for the cache blocks.\n" + b"x"*engine.BLOCK)
        with patch.object(engine, "ready", side_effect=AssertionError):
            code, stats = engine.wait(self.log, 0, 1, 10)
        self.assertEqual((code, stats["kvAvailableGiB"]), ("kv-cache-memory", -1.48))

    def test_vision_backend_failure_precedes_secondary_process_exit(self):
        error = ("ValueError: V4.1 vision supports TP/EP/DP and prefill CP without PP; "
                 "MoE A2A requires MegaMoE (CUDA, or aiter MegaMoEv2 on ROCm without CP)")
        warnings = "UserWarning: Triton is not supported on current platform\n" * 16
        tail = "\nEOFError\nReceived sigquit from a child process.\nkill_process_tree called\n"
        self.log.write_text(warnings + tail)
        self.assertEqual(engine.diagnose(self.log, "engine-exited"), "engine-exited")
        self.assertIsNone(engine.failure_code(warnings + error + tail))
        self.log.write_bytes(b"x" * (engine.BLOCK - 32) + b"\n" + error.encode() + tail.encode())
        detail = progress.details(self.run, "start", {})["failure"]
        self.assertEqual(detail["code"], "vision-moe-backend")
        self.assertNotIn("kill_process_tree", json.dumps(detail))

    def test_specific_triton_diagnosis_on_failure_only(self):
        markers = ("ValueError: Expected dtype ['fp16', 'fp32'] but got bf16\n"
                   "triton.compiler.errors.CompilationError: at 38:19:\n"
                   "swiglu_quant.py:86\nout = x1 * tl.sigmoid(x1) * x2\n")
        self.assertIsNone(engine.failure_code(markers))
        self.log.write_text("x" * (engine.BLOCK - 19) + markers + "y" * engine.BLOCK
                            + "\nEngineCore failed to start.\n")
        self.assertEqual(progress.details(self.run, "start", {})["failure"]["code"], "ascend-triton-swiglu-bf16")
        self.log.write_text(markers.replace("swiglu_quant.py", "elsewhere.py"))
        self.assertIsNone(engine.diagnose(self.log))

    def test_live_parent_and_delayed_cause(self):
        self.log.write_text("EngineCore failed to start.\n")
        def append(_):
            with self.log.open("a") as handle:
                handle.write("torch.OutOfMemoryError: NPU out of memory\n")
        with (patch.object(engine, "alive", return_value=True),
              patch.object(engine, "ready", side_effect=AssertionError), patch("time.sleep", side_effect=append)):
            self.assertEqual(engine.wait(self.log, os.getpid(), 1, 3)[0], "device-oom")

    def test_specific_fatal_messages_and_nonfatal_warnings(self):
        for text, expected in (
                ("RuntimeError: call aclnnDequantSwigluQuantV2 failed, detail:[PID: 223] 2026-12-21 "
                 "Invalid_Argument(EZ0026): Parameter clamp_limit of DequantSwigluQuant has incorrect value "
                 "0.000000. Reason: clamp_limit should be positive finite.\nEngineCore failed to start.",
                 "ascend-swiglu-limit"),
                ("WorkerProc failed to start", "worker-died"),
                ("Worker process 'Worker_TP0' died unexpectedly.", "worker-died"),
                ("OSError: [Errno 98] Address already in use", "address-in-use"),
                ("EngineCore failed to start.", "engine-core"),
                ("EngineCore failed to start.\nRuntimeError: call aclnnGroupedMatmulSwigluQuantWeightNZ failed, "
                 "detail:[PID: 222] Config_Error(EZ1013): JSON missing", "ascend-weightnz-config"),
                ("Quantization method specified in the model config (fp8) does not match the quantization method",
                 "quantization-mismatch")):
            self.assertEqual(engine.failure_code(text), expected)
        self.log.write_text("WARNING: LD_PRELOAD detected\nINFO: not supported yet\n"
                            "WARNING: failed to load optional plugin\nAvailable KV cache memory: -1.48 GiB\n")
        with patch.object(engine, "alive", return_value=True), patch.object(engine, "ready", return_value=True):
            self.assertEqual(engine.wait(self.log, 99, 1, 1), (None, {"kvAvailableGiB": -1.48}))
        with patch.object(engine, "alive", return_value=False):
            self.assertEqual(engine.wait(self.log, 99, 1, 1)[0], "engine-exited")
        self.assertEqual(engine.wait(self.log, 99, 1, 0)[0], "readiness-timeout")
