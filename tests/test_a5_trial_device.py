"""Reproduce the A5 initialization boundary without starting a Docker daemon."""
from contextlib import redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import manual_trial
import trial_device
import engine_health

IMAGE = "sha256:" + "a" * 64
BASE = "sha256:" + "b" * 64
SOURCE = "example.invalid/sglang@" + "sha256:" + "c" * 64
HBM = "HBM_OK free=131586052096 total=132338679808\n"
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

    def simulate(self, output, status=0, devices="0,1,2,3,4,5,6,7"):
        def run(cmd, *, stdout, stderr, timeout):
            self.assertEqual(stderr, subprocess.STDOUT)
            self.assertLessEqual(timeout, 180)
            stdout.write(output.encode())
            return subprocess.CompletedProcess(cmd, status)

        with patch.object(subprocess, "run", side_effect=run) as invoke:
            trial_device.probe(self.work, IMAGE, devices)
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
        row = {"profile": {"base_image": {"id": BASE, "source": SOURCE}}}
        config = self.work / "nightly.json"
        args = SimpleNamespace(prepare_image=False, image=None, image_cache=None, probe_device=True)
        with patch.dict(os.environ), patch.object(manual_trial, "prepare_base"), \
                patch.object(manual_trial, "tools") as tools, patch.object(manual_trial.site, "inputs") as inputs, \
                patch.object(trial_device, "probe") as probe, \
                patch.object(manual_trial.images.Catalog, "prepare") as prepare:
            for store in (None, "c" * 40):
                self.assertIsNone(manual_trial.prepare_image(args, row, self.work, config, "4,5", store))
                probe.assert_called_with(self.work, BASE, "4,5")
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
            probe.assert_called_once_with(self.work, IMAGE, "0")
