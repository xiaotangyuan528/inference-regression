"""No device access. The double records both registration and pointer lookup results."""
import ctypes
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts/daily"), str(ROOT / "tasks/daily")]
import host_register_probe as probe
import engine_health


def assign(pointer, *_):
    ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))[0] = 0x10040
    return 0


class HostRegistration(unittest.TestCase):
    def test_compare_flags_and_cleanup(self):
        acl = Mock()
        acl.aclrtMallocHost.side_effect = assign
        acl.aclrtHostRegisterV2.side_effect = [107000, 0]
        acl.aclrtHostGetDevicePointer.side_effect = lambda addr, ptr, flags: assign(ptr)
        acl.aclrtFreeHost.return_value = acl.aclrtHostUnregister.return_value = 0
        first = probe.sample(acl, probe.MAPPED | probe.PINNED)
        self.assertEqual(first["register"], 107000)
        acl.aclrtHostRegisterV2.assert_called_once_with(0x11000, 532480, 0x10000002)
        acl.aclrtHostUnregister.assert_not_called()
        second = probe.sample(acl, probe.MAPPED)
        self.assertTrue(second["mapped"])
        acl.aclrtHostUnregister.assert_called_once_with(0x11000)
        self.assertEqual(acl.aclrtFreeHost.call_count, 2)

    def test_image_is_pinned_and_only_one_allocated_device_is_visible(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "image-id.txt").write_text("sha256:" + "a" * 64)
            (p / "physical-npus.txt").write_text("3,4,7")
            cmd = probe.command(p)
            self.assertEqual(cmd[7], "/dev/davinci3")
            self.assertNotIn("/dev/davinci4", cmd)
            self.assertNotIn("--privileged", cmd)
            self.assertEqual(cmd[-4], "sha256:" + "a" * 64)
            (p / "image-id.txt").write_text("latest")
            with self.assertRaises(ValueError):
                probe.command(p)

    def test_underlying_cann_code_is_preferred(self):
        error = ("Failed to register host-mapped device memory addr=0x100002eb6000 size=532480 "
                 "status=107000 [278,278][ascend_buffer.cc:205,MakeHostMappedDeviceBuffer]\n")
        generic = "RuntimeError: -1, failed to allocate host-pinned memory, init transport failed, nodeId=1"
        self.assertEqual(engine_health.failure_code(generic), "ascend-host-buffer")
        self.assertEqual(engine_health.failure_code(error + generic), "ascend-host-register")
        self.assertIsNone(engine_health.failure_code("Available KV cache memory: 76.39 GiB"))
