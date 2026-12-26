"""Reproduce the A5 initialization boundary without starting a Docker daemon."""
from contextlib import redirect_stdout
import hashlib
import importlib
from importlib import metadata
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import manual_trial
import trial_device
import engine_health

IMAGE = "sha256:" + "a" * 64
BASE = "sha256:" + "b" * 64
SOURCE = "example.invalid/sglang@" + "sha256:" + "c" * 64
HBM = "HBM_OK free=131586052096 total=132338679808\n"
SG_MODULES = ("sglang.launch_server", "sglang.srt.model_loader", "sgl_kernel_npu")
IMPORTED = "".join(f"DEVICE_IMPORT=ready {module}\n" for module in SG_MODULES)
TRITON = "DEVICE_TRITON=ready npu\n"
SYMBOL = ("OSError: /usr/local/lib/sgl_kernel_npu/lib/libsgl_kernel_npu.so: undefined symbol: "
          "_ZN8pybind116detail11type_casterIN2at6TensorEvE4loadENS_6handleEb\n")
ERROR = ("RuntimeError: aclrtGetMemInfo(ACL_HBM_MEM, &device_free, &device_total), error code is 107002\n"
         "Inner_Error_Failed_Load_Package_To_Device(E39011): Failed to load the package "
         "cann-hybm-compat.tar.gz on the device.\nTsdOpen failed. devId=0\n")


class DeviceTrial(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.stdout = io.StringIO()
        out = redirect_stdout(self.stdout)
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def simulate(self, output, status=0, devices="0,1,2,3,4,5,6,7", **kwargs):
        def run(cmd, *, stdout, stderr, timeout):
            self.assertEqual(stderr, subprocess.STDOUT)
            self.assertLessEqual(timeout, 180)
            stdout.write(output.encode())
            return subprocess.CompletedProcess(cmd, status)

        with patch.object(subprocess, "run", side_effect=run) as invoke:
            trial_device.probe(self.work, IMAGE, devices, **kwargs)
        return invoke.call_args.args[0]

    def test_device_command_reads_only_first_card_and_does_not_leak_site(self):
        cmd = self.simulate(HBM, devices="6,7")
        self.assertIn("/dev/davinci6", cmd)
        self.assertNotIn("/dev/davinci7", cmd)
        self.assertNotIn("--privileged", cmd)
        self.assertEqual(cmd[cmd.index("--network") + 1], "none")
        self.assertIn(IMAGE, cmd)
        self.assertTrue(all(arg.endswith(":ro") for i, arg in enumerate(cmd) if cmd[i - 1] == "-v"))
        self.assertNotIn("--env-file", cmd)
        self.assertNotIn("TRITON_CACHE_DIR", str(cmd))
        self.assertFalse(manual_trial.ENGINES["vllm_ascend"].probe_triton)
        self.assertNotIn("/home/models", str(cmd))
        self.assertIn("DEVICE_PROBE=ready host=6", self.stdout.getvalue())
        self.assertNotIn("DAILY_STATUS=passed", self.stdout.getvalue())
        npu = Mock()
        npu.mem_get_info.return_value = 131586052096, 132338679808
        with patch.dict(sys.modules, torch=SimpleNamespace(npu=npu, __version__="2.13.0+cpu"),
                        torch_npu=SimpleNamespace(__version__="2.13.0")):
            exec(cmd[-1], {})
        npu.set_device.assert_called_once_with(0)
        npu.mem_get_info.assert_called_once_with(0)
        self.assertTrue(self.stdout.getvalue().endswith(HBM))

    def test_sglang_vendor_and_finished_import_the_same_modules_without_loader_overrides(self):
        self.assertEqual(manual_trial.device_requirements({"engine": "sglang"}), SG_MODULES)
        self.assertEqual(manual_trial.device_requirements({"engine": "vllm_ascend"}), ())
        for base in (True, False):
            cmd = self.simulate(HBM + IMPORTED, imports=SG_MODULES, native=True, base=base)
            self.assertNotIn("--entrypoint", cmd)
            start = cmd[cmd.index(IMAGE):cmd.index("-B")]
            expected = [IMAGE, "python3"] if base else [IMAGE, "/bin/bash", "-c", 'exec python "$@"', "probe"]
            self.assertEqual(start, expected)
            self.assertNotIn("TORCH_USE_RTLD_GLOBAL", str(cmd))
            self.assertNotIn("LD_PRELOAD", str(cmd))
            self.assertNotIn("--env-file", cmd)
            self.assertNotIn("--privileged", cmd)
            program = cmd.index("-c", cmd.index("-B")) + 1
            npu = Mock()
            npu.mem_get_info.return_value = 131586052096, 132338679808
            output = io.StringIO()
            with patch.dict(sys.modules, torch=SimpleNamespace(npu=npu, __version__="2.15.0+cpu"),
                            torch_npu=SimpleNamespace(__version__="2.15.0")), \
                    patch.object(sys, "argv", ["-c", *cmd[program + 1:]]), \
                    patch.object(metadata, "version", return_value="1.0"), \
                    patch.object(importlib, "import_module") as loader, redirect_stdout(output):
                exec(cmd[program], {})
                self.assertEqual(sys.argv, ["-c"])
            self.assertEqual(loader.call_args_list, [call(module) for module in SG_MODULES])
            self.assertIn(IMPORTED, output.getvalue())
            self.assertIn("DEVICE_PACKAGE=sgl_kernel_npu 1.0", output.getvalue())

    def test_triton_resolves_the_npu_target_in_a_private_cache(self):
        caches = set()
        for base in (True, False):
            cmd = self.simulate(HBM + IMPORTED + TRITON, imports=SG_MODULES, native=True, base=base, triton=True)
            self.assertNotIn("--entrypoint", cmd)
            cache, = [arg for arg in cmd[:cmd.index(IMAGE)] if arg.startswith("TRITON_CACHE_DIR=")]
            self.assertRegex(cache, r"^TRITON_CACHE_DIR=/tmp/kvclient-probe-[0-9a-f]{32}$")
            caches.add(cache)
            program = cmd[cmd.index("-c", cmd.index("-B")) + 1]
            self.assertIn(trial_device.TRITON_PROBE, program)
            active = Mock()
            runtime = SimpleNamespace(driver=SimpleNamespace(active=active))
            with patch.dict(sys.modules, {"triton.runtime": runtime}), \
                    patch.object(metadata, "version", return_value="3.6.0.post3"):
                active.get_current_target.return_value = SimpleNamespace(backend="cpu")
                out = io.StringIO()
                with redirect_stdout(out), self.assertRaisesRegex(RuntimeError, "NPU backend"):
                    exec(trial_device.TRITON_PROBE, {})
                self.assertNotIn(TRITON, out.getvalue())
                active.get_current_target.return_value = SimpleNamespace(backend="npu")
                with redirect_stdout(out):
                    exec(trial_device.TRITON_PROBE, {})
                self.assertEqual(out.getvalue().count(TRITON), 1)
                self.assertEqual(active.get_current_target.call_count, 2)
        self.assertEqual(len(caches), 2)

    def test_successful_import_is_insufficient_for_a_triton_engine(self):
        for evidence, status in (("", 0), (TRITON * 2, 0), ("DEVICE_TRITON=ready cpu\n", 0), (TRITON, 1)):
            with self.subTest(evidence=evidence, status=status), self.assertRaisesRegex(ValueError, "incomplete"):
                self.simulate(HBM + IMPORTED + evidence, status, imports=SG_MODULES, triton=True)
            (self.work / "device-probe.log").unlink()
        self.assertNotIn("DEVICE_PROBE=ready", self.stdout.getvalue())

    def test_triton_aten_conflict_requires_both_markers_and_does_not_leak_build_output(self):
        compile_error = "RuntimeError: Failed to compile /tmp/private/npu_utils.cpp, error: In file included from\n"
        cpp = "torch/include/ATen/ATen.h:9:2: error: #error C++20 or later compatible compiler is required to use ATen.\n"
        with self.assertRaisesRegex(ValueError, "Triton.*C\\+\\+20") as error:
            self.simulate(HBM + IMPORTED + compile_error + cpp, 1, imports=SG_MODULES, triton=True)
        self.assertNotIn("private", str(error.exception) + self.stdout.getvalue())
        log = self.work / "device-probe.log"
        self.assertIsNone(engine_health.failure_code(compile_error + cpp))
        for fragment in (compile_error, cpp, compile_error.replace("npu_utils", "other") + cpp):
            log.write_text(fragment)
            self.assertEqual(engine_health.diagnose(log, "engine-exited"), "engine-exited")
        log.write_text(compile_error + ("x" * engine_health.BLOCK) + cpp + "\nEOFError\n")
        self.assertEqual(engine_health.diagnose(log, "engine-exited"), "triton-aten-standard")

    def test_probe_uses_only_the_selected_moe_dispatcher_and_checks_its_callables(self):
        with self.assertRaisesRegex(ValueError, "moe_a2a_backend"):
            manual_trial.device_requirements({"engine": "sglang", "engine_options": {"moe_a2a_backend": "os:execv"}})
        for backend, extra in (
            ("deepep", ("deep_ep:Buffer", "deep_ep:Config")),
            ("ascend_ops", ("sglang.srt.layers.moe.token_dispatcher.ascend_ops:AscendOpsDispatcher",
                            "torch_npu:npu_moe_distribute_dispatch_v2", "torch_npu:npu_moe_distribute_combine_v2")),
        ):
            requirements = manual_trial.device_requirements(
                {"engine": "sglang", "engine_options": {"moe_a2a_backend": backend}})
            self.assertEqual(requirements, SG_MODULES + extra)
            available = {}
            for item in requirements:
                module, _, attr = item.partition(":")
                obj = available.setdefault(module, SimpleNamespace())
                if attr:
                    setattr(obj, attr, Mock())

            def run_probe():
                out = io.StringIO()
                with patch.object(sys, "argv", ["-c", *requirements]), \
                        patch.object(importlib, "import_module", side_effect=available.__getitem__), \
                        patch.object(metadata, "version", return_value="ok"), redirect_stdout(out):
                    exec(trial_device.IMPORT_PROBE, {})
                return out.getvalue()

            out = run_probe()
            for req in requirements:
                self.assertIn("DEVICE_IMPORT=ready " + req + "\n", out)
            for req in extra:
                module, _, attr = req.partition(":")
                with patch.object(available[module], attr, None), self.assertRaisesRegex(ImportError, attr):
                    run_probe()
            with self.assertRaisesRegex(ValueError, extra[0].split(":")[0]):
                self.simulate(HBM + IMPORTED, 0, imports=requirements)
            (self.work / "device-probe.log").unlink()

    def test_deepep_missing_reports_the_actual_import_before_parent_shutdown(self):
        error = "ModuleNotFoundError: No module named 'deep_ep'\n"
        with self.assertRaisesRegex(ValueError, "缺少 deep_ep"):
            self.simulate(HBM + IMPORTED + error, 1, imports=SG_MODULES + ("deep_ep:Buffer",))
        log = self.work / "device-probe.log"
        log.write_text("x" * (engine_health.BLOCK - 20) + "\n" + error + "ImportError: DeepEP is not available\n")
        self.assertEqual(engine_health.diagnose(log, "engine-exited"), "deepep-missing")
        self.assertIsNone(engine_health.failure_code(error))
        log.write_text(error.replace("deep_ep", "deep_ep_cpp"))
        self.assertEqual(engine_health.diagnose(log, "engine-exited"), "engine-exited")

    def test_hbm_does_not_certify_sglang_and_failure_is_diagnosed_without_relaying_log(self):
        for sample, rc in ((HBM, 0), (HBM + IMPORTED.splitlines()[0] + "\n", 0),
                           (HBM + IMPORTED * 2, 0), (IMPORTED, 0), (HBM + IMPORTED, 1)):
            with self.subTest(sample=sample, rc=rc), self.assertRaisesRegex(ValueError, "incomplete"):
                self.simulate(sample, rc, imports=SG_MODULES)
            (self.work / "device-probe.log").unlink()
        with self.assertRaisesRegex(ValueError, "libsgl_kernel_npu.so.*未解析符号") as error:
            self.simulate(HBM + "private\n" + SYMBOL, 1, imports=SG_MODULES, native=True, base=True)
        self.assertNotIn("private", str(error.exception) + self.stdout.getvalue())
        self.assertNotIn("DEVICE_PROBE=ready", self.stdout.getvalue())
        log = self.work / "base-device-probe.log"
        self.assertEqual(engine_health.diagnose(log, "engine-exited"), "sglang-kernel-symbol")
        self.assertIsNone(engine_health.failure_code(SYMBOL))
        log.write_text(SYMBOL.replace("libsgl_kernel_npu", "libother"))
        self.assertEqual(engine_health.diagnose(log, "engine-exited"), "engine-exited")

    def test_soc_init_diagnostic_needs_both_acl_code_and_device_message(self):
        acl = "RuntimeError: NPU function error: aclInit, error code is 507008\n"
        soc = "[Error]: Failed to obtain the SOC version.\n"
        with self.assertRaisesRegex(ValueError, "aclInit 507008.*SoC.*入口") as error:
            self.simulate(acl + "private\n" + soc, 1, imports=SG_MODULES, native=True)
        self.assertNotIn("private", str(error.exception) + self.stdout.getvalue())
        self.assertNotIn("DEVICE_PROBE=ready", self.stdout.getvalue())
        log = self.work / "device-probe.log"
        self.assertEqual(engine_health.diagnose(log, "engine-exited"), "ascend-soc-init")
        self.assertIsNone(engine_health.failure_code(acl + soc))
        for partial in (acl, soc, acl.replace("aclInit", "aclrtOther") + soc):
            log.write_text(partial)
            self.assertEqual(engine_health.diagnose(log, "engine-exited"), "engine-exited")
        log.write_text(acl + "x" * engine_health.BLOCK + "\n[Init][Version]init SoC version failed.")
        self.assertEqual(engine_health.diagnose(log), "ascend-soc-init")

    def test_hybm_error_precedes_secondary_context_failure(self):
        with self.assertRaisesRegex(ValueError, "E39011.*cann-hybm-compat"):
            self.simulate(ERROR, 1)
        path = self.work / "device-probe.log"
        self.assertEqual(path.read_text(), ERROR)
        self.assertEqual(engine_health.diagnose(path, "engine-exited"), "ascend-hybm-load")
        self.assertIsNone(engine_health.failure_code(ERROR))
        self.assertNotIn("DEVICE_PROBE=ready", self.stdout.getvalue())
        path.write_text(ERROR.splitlines()[0])
        self.assertEqual(engine_health.diagnose(path, "engine-core"), "ascend-runtime-context")
        path.write_text("access cann-hybm-compat.tar.gz 107002\n")
        self.assertEqual(engine_health.diagnose(path, "engine-exited"), "engine-exited")
        path.write_text("x" * (engine_health.BLOCK - 150) + "\n" + ERROR)
        self.assertEqual(engine_health.diagnose(path), "ascend-hybm-load")

    def test_hybm_hash_is_diagnostic_only(self):
        package = self.work / "vendors/cust/op_impl/aicpu/hybm/kernel/cann-hybm-compat.tar.gz"
        package.parent.mkdir(parents=True)
        data = b"diagnostic" * 120000
        package.write_bytes(data)
        npu = Mock()
        npu.mem_get_info.return_value = 131586052096, 132338679808
        with patch.dict(os.environ, ASCEND_OPP_PATH=str(self.work)), \
                patch.dict(sys.modules, torch=SimpleNamespace(npu=npu, __version__="2.13.0+cpu"),
                           torch_npu=SimpleNamespace(__version__="2.13.0")):
            exec(trial_device.PROBE, {})
            self.assertIn("HYBM_SHA256=" + hashlib.sha256(data).hexdigest(), self.stdout.getvalue())
            with patch.object(Path, "open", side_effect=PermissionError("diagnostic unavailable")):
                exec(trial_device.PROBE, {})
            self.assertIn("HYBM_DIAGNOSTIC=PermissionError", self.stdout.getvalue())
            self.assertEqual(self.stdout.getvalue().count(HBM), 2)

    def test_zero_exit_alone_or_malformed_samples_cannot_pass(self):
        for text, status in (("", 0), (HBM, 1), (HBM * 2, 0), ("HBM_OK free=2 total=1\n", 0),
                             ("HBM_OK free=0 total=1\n", 0), ("HBM_OK free=-1 total=100\n", 0)):
            with self.subTest(text=text, status=status), self.assertRaisesRegex(ValueError, "incomplete"):
                self.simulate(text, status)
            (self.work / "device-probe.log").unlink()
        self.assertNotIn("DEVICE_PROBE=ready", self.stdout.getvalue())

    def test_timeout_cleans_only_the_labelled_container_by_full_id(self):
        for cid, owner, count in (("f" * 64, "owner", 3), ("f" * 64, "wrong", 2), ("short", "owner", 1)):
            with self.subTest(cid=cid, owner=owner):
                (self.work / "device-probe.cid").write_text(cid)
                steps = [subprocess.TimeoutExpired("docker", 180),
                         subprocess.CompletedProcess([], 0, stdout=owner), subprocess.CompletedProcess([], 0)]
                with patch.object(subprocess, "run", side_effect=steps) as invoke, \
                        patch.object(trial_device.uuid, "uuid4", return_value=SimpleNamespace(hex="owner")), \
                        self.assertRaisesRegex(ValueError, "超时"):
                    trial_device.probe(self.work, IMAGE, "0,1")
                self.assertEqual(invoke.call_count, count)
                if count == 3:
                    self.assertEqual(invoke.call_args.args[0], ["docker", "rm", "--force", cid])
                (self.work / "device-probe.log").unlink()

    def test_probe_gates_build_and_reused_images(self):
        row = {"profile": {"engine": "sglang", "base_image": {"id": BASE, "source": SOURCE}},
               "launch_env": {"UCM_ASCEND_INIT": "image"}}
        config = self.work / "nightly.json"
        args = SimpleNamespace(prepare_image=False, image=None, image_cache=None, probe_device=True)
        with patch.dict(os.environ), patch.object(manual_trial, "prepare_base"), \
                patch.object(manual_trial, "tools") as tools, patch.object(manual_trial.site, "inputs") as inputs, \
                patch.object(trial_device, "probe") as probe, \
                patch.object(manual_trial.images.Catalog, "prepare") as prepare:
            for store in (None, "c" * 40):
                self.assertIsNone(manual_trial.prepare_image(args, row, self.work, config, "4,5", store))
                probe.assert_called_with(self.work, BASE, "4,5", imports=SG_MODULES, native=True, base=True, triton=True)
            inputs.assert_not_called()
            prepare.assert_not_called()
            args.probe_device = False
            probe.side_effect = ValueError("failed before build")
            with self.assertRaisesRegex(ValueError, "before build"):
                manual_trial.prepare_image(args, row, self.work, config, "4,5", "c" * 40)
            tools.assert_not_called()
            args.image = IMAGE
            prepare.side_effect = ValueError("wrong base")
            probe.reset_mock()
            with self.assertRaisesRegex(ValueError, "wrong base.*--image"):
                manual_trial.prepare_image(args, row, self.work, config, "0", "c" * 40)
            probe.assert_not_called()
            prepare.side_effect = None
            args.prepare_image = True
            self.assertEqual(manual_trial.prepare_image(args, row, self.work, config, "0"), IMAGE)
            probe.assert_not_called()
            args.prepare_image = False
            probe.side_effect = None
            self.assertEqual(manual_trial.prepare_image(args, row, self.work, config, "0"), IMAGE)
            probe.assert_called_once_with(self.work, IMAGE, "0", imports=SG_MODULES, native=True, base=False, triton=True)

    def test_fresh_image_checks_both_environments_and_build_only_uses_no_device(self):
        row = {"profile": {"engine": "sglang", "base_image": {"id": BASE, "source": SOURCE}},
               "launch_env": {"UCM_ASCEND_INIT": "image"}}
        args = SimpleNamespace(prepare_image=False, image=None, image_cache=None,
                               probe_device=False, tools_archive=None)
        with patch.dict(os.environ), patch.object(manual_trial, "prepare_base"), \
                patch.object(manual_trial, "tools", return_value="/tools"), \
                patch.object(manual_trial.site, "inputs"), patch.object(subprocess, "run"), \
                patch.object(subprocess, "check_output", return_value=IMAGE), \
                patch.object(manual_trial.trial_mooncake, "build_store", return_value=IMAGE), \
                patch.object(manual_trial.images.Catalog, "prepare", return_value=IMAGE), \
                patch.object(trial_device, "probe") as probe:
            for store in (None, "c" * 40):
                for build_only in (True, False):
                    args.prepare_image = build_only
                    probe.reset_mock()
                    image = manual_trial.prepare_image(args, row, self.work, self.work / "config", "3,5", store)
                    self.assertEqual(image, IMAGE)
                    self.assertEqual(probe.call_args_list, [] if build_only else [
                        call(self.work, BASE, "3,5", imports=SG_MODULES, native=True, base=True, triton=True),
                        call(self.work, IMAGE, "3,5", imports=SG_MODULES, native=True, triton=True)])
