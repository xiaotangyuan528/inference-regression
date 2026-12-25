"""Offline checks for engine selection, same-request replay and evidence gates."""
import io
import os
import runpy
from types import SimpleNamespace
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tasks/daily"))
import cache_evidence as ev
import case_config
import case_probe
import launch_case
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/daily"))
import matrix


class Matrix(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.plugin = self.root / "libkvclient_mooncake_plugin.so"
        self.plugin.write_bytes(b"fixture")
        self.mc = self.root / "master.json"
        self.mc.write_text(json.dumps(dict(master_server_address="localhost:50051",
                                           global_segment_size=1024, local_buffer_size=4096)))
        self.env = dict(MC_EXTERNAL_STORE_PLUGIN=str(self.plugin), UCM_MOONCAKE_CONFIG=str(self.mc))

    def profile(self, n):
        kind = {1: "deepseek_v41", 3: "glm5_next", 4: "deepseek_v41", 5: "glm_moe_dsa"}[n]
        config = {"model_type": kind}
        if n == 3:
            config["text_config"] = dict(model_type="glm5_next_text", num_hidden_layers=45, hidden_size=4096)
        if n in (1, 4):
            config["text_config"] = dict(model_type="deepseek_v41_text", num_hidden_layers=40, hidden_size=5120)
        if n == 5:
            config.update(num_hidden_layers=78, hidden_size=6144)
        (self.root / "config.json").write_text(json.dumps(config))
        return case_config.resolve(f"TC-0{n}", str(self.root), "0,1", 2)

    def command(self, n):
        return launch_case.command(self.profile(n), self.root, "8080",
                                   {"kv_connector_extra_config": {"UCM_CONFIG_FILE": "ucm.yaml"}}, self.env)

    def test_checkpoint_shape_is_bound_to_the_language_stack(self):
        for n in (1, 3, 4, 5):
            case = self.profile(n)
            self.assertRegex(case["model_config_sha256"], "[a-f0-9]{64}")
            path = self.root / "config.json"
            data = json.loads(path.read_text())
            text = data.get("text_config", data)
            data["vision_config"] = dict(text)
            text["num_hidden_layers"] -= 1
            path.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "num_hidden_layers"):
                case_config.resolve(case["id"], str(self.root), "0,1", 2)
            text["num_hidden_layers"] += 1
            text["hidden_size"] = 3
            path.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "hidden_size"):
                case_config.resolve(case["id"], str(self.root), "0,1", 2)
        self.profile(1)
        data = json.loads(path.read_text())
        data["text_config"]["model_type"] = "deepseek_v41_vision"
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "text_config"):
            case_config.resolve("TC-01", str(self.root), "0,1", 2)

    def test_launch_matrix(self):
        for n in (1, 3, 4, 5):
            with self.subTest(n=n):
                args = self.command(n)
                self.assertEqual("sglang.launch_server" in args, n >= 4)
                if n < 4:
                    transfer = json.loads(args[args.index("--kv-transfer-config") + 1])
                    self.assertEqual(transfer["kv_connector"], "DailyConnector")
                    if n == 3:
                        self.assertTrue(transfer["kv_connector_extra_config"]["use_layerwise"])
                elif n == 4:
                    self.assertEqual(args[args.index("--hicache-storage-backend") + 1], "mooncake")
                else:
                    self.assertNotIn("--enable-hierarchical-cache", args)
                    self.assertIn("--enable-unified-cache-external-linker", args)
                    cfg = json.loads(args[args.index("--unified-cache-external-linker-config") + 1])
                    self.assertEqual(cfg["linker"], "DailyDirectLinker")
                    self.assertEqual(cfg["linker_extra_config"]["UCM_CONFIG_FILE"], "ucm.yaml")
                if n in (3, 4):
                    conf = (self.root / "kvclient.conf").read_text()
                    self.assertIn("inference.engine=" + ("sglang" if n == 4 else "vllm_ascend"), conf)
                    self.assertIn("transport.provider_type=FAKE", conf)
                    self.assertEqual(json.loads((self.root / "runtime/mooncake.json").read_text())["global_segment_size"], 0)
                    self.assertEqual(json.loads(self.mc.read_text())["global_segment_size"], 1024)

    def test_batch_preserves_dsh_and_failure(self):
        rows = {name: dict(image=name, model="/weights", devices="0,1", mooncake="/mc.json")
                for name in matrix.catalog({})}
        with patch.object(matrix.subprocess, "run") as run:
            run.side_effect = [SimpleNamespace(returncode=rc) for rc in (0, 2, 0, 0, 0)]
            self.assertEqual(matrix.submit(rows, {
                "UCM_DAILY_WHEEL_BASE": "release", "UCM_DAILY_MOONCAKE_BASE": "plugin",
                "UCM_DAILY_SDK_SHA": "a" * 40, "UCM_DAILY_MC_SHA": "b" * 40,
            }), 2)
            self.assertEqual(run.call_count, 5)
            catalog = matrix.catalog({})
            self.assertEqual(run.call_count, len(catalog))
            for call, name in zip(run.call_args_list, catalog):
                self.assertEqual(call.args[0][-1], "dsh")
                self.assertEqual(call.kwargs["env"]["UCM_DAILY_CASE"], name)
                self.assertEqual("UCM_DAILY_WHEEL_BASE" in call.kwargs["env"], name not in {"TC-03", "TC-04"})
                self.assertEqual("UCM_DAILY_MOONCAKE_BASE" in call.kwargs["env"], name in {"TC-03", "TC-04"})
                self.assertEqual("UCM_MOONCAKE_CONFIG" in call.kwargs["env"], name in {"TC-03", "TC-04"})

    def test_observe_block(self):
        module = "ucm.integration.vllm.ucm_connector"
        base = type("Base", (), {"wait_for_save": lambda self: 11,
                                 "start_load_kv": lambda self, context: context})
        events = self.root / "events"
        with patch.dict(sys.modules, {module: SimpleNamespace(UCMConnector=base)}), patch.dict(
            os.environ, DAILY_CONNECTOR_BACKEND="ucm", DAILY_IO_EVENTS=str(events)
        ):
            connector = runpy.run_path(str(Path(case_config.__file__).with_name("daily_connector.py")))["DailyConnector"]()
            connector.connector = type("UCMDirectConnector", (), {"use_layerwise": False})()
            self.assertEqual(connector.wait_for_save(), 11)
            self.assertEqual(connector.start_load_kv(42), 42)
            connector.connector = type("UCMFAWAConnector", (), {"use_layerwise": False})()
            connector.wait_for_save()
            connector.start_load_kv(42)
            connector.connector.use_layerwise = True
            connector.wait_for_save()
            self.assertEqual(events.read_text().splitlines(), ["block-save", "block-load"] * 2)

    def test_layer_callbacks_do_not_mask_failure(self):
        module = "vllm_ascend.distributed.kv_transfer.kv_pool.ascend_store.ascend_store_connector"
        class Base:
            use_layerwise = True

            def save_kv_layer(self, *args, **kwargs):
                return 17

            def wait_for_layer_load(self, layer):
                if layer == "failed":
                    raise RuntimeError("failure")

        events = self.root / "events"
        with patch.dict(sys.modules, {module: SimpleNamespace(AscendStoreConnector=Base)}), patch.dict(
            os.environ, DAILY_CONNECTOR_BACKEND="mooncake", DAILY_IO_EVENTS=str(events)
        ):
            connector = runpy.run_path(str(Path(case_config.__file__).with_name("daily_connector.py")))["DailyConnector"]()
            self.assertEqual(connector.save_kv_layer("0", None, None), 17)
            connector.wait_for_layer_load("0")
            with self.assertRaises(RuntimeError):
                connector.wait_for_layer_load("failed")
            self.assertEqual(events.read_text().splitlines(), ["layer-save", "layer-load"])

    def test_batch_preserves_business_failure(self):
        row = {"image": "fixture", "model": "/model", "devices": "0"}
        with patch.object(matrix.subprocess, "run") as run:
            for code, expected in [(0, 0), (1, 1), (2, 2), (3, 3), (127, 2)]:
                run.return_value.returncode = code
                self.assertEqual(matrix.submit({"TC-01": row}, {"UCM_DAILY_WHEEL_BASE": "release"}), expected)

    def test_missing_plugin(self):
        self.plugin.unlink()
        with self.assertRaisesRegex(ValueError, "plugin"):
            self.command(3)

    def test_reject_native_hits_and_missing_mode(self):
        checks, missing = ev.assess(self.profile(3), "readback", {ev.EXTERNAL: 10}, "", [], [], self.cache)
        self.assertFalse(checks["written_objects_read"])
        self.assertIn("layer-load", missing)
        self.assertTrue(any("plugin" in x for x in missing))
        _, missing = ev.assess(self.profile(5), "readback", {ev.PREFETCH: 9}, "", [], ["key"], self.cache)
        self.assertIn("SGLang per-layer load evidence unavailable", missing)

    def exercise(self, n, answer="Shanghai", direct=False):
        case = self.profile(n)
        payloads = []
        for phase in ("write", "readback"):
            write = phase == "write"
            out = self.root / phase
            out.mkdir()
            key = self.cache / "x.bin"
            (self.cache / "warmup.bin").write_bytes(b"warmup")
            logs = (f"Initialized external store: {self.root / 'runtime/plugin/lib/libkvclient_mooncake_plugin.so'}\nhicache_mem_layout='page_first'"
                    if n in (3, 4) else f"AsuStore::TransProviderBackend to fake. AsuStore::FakeBackendPath to {self.cache}.")
            (self.root / (phase + "-engine.log")).write_text(logs)
            sent = False

            def respond(req, timeout, write=write, key=key):
                nonlocal sent
                if req.data:
                    payloads.append(req.data)
                    if write:
                        key.write_bytes(b"kv")
                    else:
                        key.read_bytes()
                    sent = True
                    event = ("layer" if n == 3 else "block") + ("-save" if write else "-load")
                    with (self.root / "callbacks.log").open("a") as log:
                        if direct:
                            event = "direct-save" if write else "direct-load:0:2:0\ndirect-load:0:2:1\ndirect-load:1:2:0\ndirect-load:1:2:1"
                        log.write(event + "\n")
                    return io.BytesIO(json.dumps({"choices": [{"message": {"content": answer}}]}).encode())
                names = {1: [case_probe.WRITE[0], *case_probe.READ[:2]], 3: [ev.EXTERNAL],
                         4: [ev.PREFETCH], 5: [ev.PREFETCH, case_probe.WRITE[1], case_probe.READ[2]]}
                return io.BytesIO("\n".join(f"{k} {int(sent)}" for k in names[n]).encode())

            with patch.object(case_probe, "build_opener") as opener, patch.object(ev, "FileReads") as watch:
                opener.return_value.open.side_effect = respond
                watch.return_value.collect.return_value = [] if write else ["x.bin"]
                rc = case_probe.run(case, out, self.cache, self.root, "http://localhost")
                watch.assert_called_once_with(self.cache, set() if write else {"x.bin"})
                if rc:
                    return rc
        self.assertEqual(payloads[0], payloads[1])
        return 0

    def test_tc05_page_only_is_incomplete(self):
        with (patch.object(case_probe.time, "monotonic", side_effect=[0, 61]),
              self.assertRaisesRegex(case_probe.Incomplete, "SGLang Direct Linker")):
            self.exercise(5)

    def test_direct_replay(self):
        self.assertEqual(self.exercise(5, direct=True), 0)
        self.assertFalse(ev.complete_direct_load(["direct-load:1:2:0", "direct-load:2:2:1"]))
        self.assertFalse(ev.complete_direct_load(["direct-load:1:2:0"] * 2))

    def test_all_load_ranks_required(self):
        first = ["direct-load:0:2:0", "direct-load:0:2:1"]
        self.assertTrue(ev.complete_direct_load(first))
        self.assertFalse(ev.complete_direct_load(first, 2))
        self.assertFalse(ev.complete_direct_load(first + ["direct-load:1:2:0"], 2))
        self.assertFalse(ev.complete_direct_load(first + ["direct-load:1:3:0", "direct-load:1:3:1",
                                                         "direct-load:1:3:2"], 2))

    def test_direct_wait(self):
        def wait(tasks):
            if tasks == ["bad"]:
                raise RuntimeError("failed")
        adapter = SimpleNamespace(submit_offload=lambda t: t,
                                  submit_prepared_load_layer=lambda p, i: p[i], wait=wait)
        class Base:
            num_layers = 2
            _tp_rank = 0

            def _create_adapter(self, params, extra_config):
                return adapter
        events = self.root / "callbacks.log"
        modules = {"ucm.integration.sglang.ucm_direct_linker": SimpleNamespace(UcmDirectLinker=Base)}
        with patch.dict(sys.modules, modules), patch.dict(os.environ, DAILY_IO_EVENTS=str(events)):
            cls = runpy.run_path(str(Path(ev.__file__).with_name("daily_direct_linker.py")))["DailyDirectLinker"]
            a = cls()._create_adapter(None, {})
            a.wait(a.submit_offload([]))
            with self.assertRaises(RuntimeError):
                a.wait(a.submit_prepared_load_layer([["bad"]], 0))
            self.assertEqual(events.read_text().splitlines(), ["direct-io-error"])
            events.unlink()
            a.wait(a.submit_offload(["ok"]))
            for i in range(2):
                a.wait(a.submit_prepared_load_layer([[1], [2]], i))
            self.assertTrue(ev.complete_direct_load(events.read_text().splitlines()))
            self.assertEqual(events.read_text().splitlines()[0], "direct-save")

    def test_wrong_answer(self):
        self.assertEqual(self.exercise(3, "Shenzhen"), 1)

    @unittest.skipUnless(sys.platform.startswith("linux"), "requires Linux inotify")
    def test_real_file_access(self):
        p = self.cache / "x.bin"
        p.write_bytes(b"kv")
        watch = ev.FileReads(self.cache, {p.name})
        self.addCleanup(watch.close)
        self.assertEqual(watch.collect(), [])
        p.read_bytes()
        self.assertEqual(watch.collect(), [p.name])


def replay(n):
    def check(self):
        self.assertEqual(self.exercise(n), 0)
    return check


for number in (1, 3, 4):
    setattr(Matrix, f"test_replay_tc0{number}", replay(number))


if __name__ == "__main__":
    unittest.main()
