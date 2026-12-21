"""Compare CANN host registration flags in the previous run's Docker image, without vLLM."""
import ctypes as c
import json
from pathlib import Path
import re
import subprocess
import sys

MAPPED, PINNED = 0x2, 0x10000000
SIZE, ALIGN = 532480, 4096


def api():
    acl = c.CDLL("libascendcl.so")
    ptr, out = c.c_void_p, c.POINTER(c.c_void_p)
    for name, kinds in {
        "aclInit": [c.c_char_p], "aclFinalize": [], "aclrtSetDevice": [c.c_int],
        "aclrtMallocHost": [out, c.c_size_t], "aclrtFreeHost": [ptr],
        "aclrtHostRegisterV2": [ptr, c.c_uint64, c.c_uint32],
        "aclrtHostGetDevicePointer": [ptr, out, c.c_uint32], "aclrtHostUnregister": [ptr],
    }.items():
        fn = getattr(acl, name)
        fn.restype, fn.argtypes = c.c_int, kinds
    return acl


def sample(acl, flags):
    allocated, device = c.c_void_p(), c.c_void_p()
    result = dict(flags=hex(flags), size=SIZE)
    result["malloc"] = acl.aclrtMallocHost(c.byref(allocated), SIZE + ALIGN - 1)
    if result["malloc"] or not allocated.value:
        return result
    address = (allocated.value + ALIGN - 1) & ~(ALIGN - 1)
    try:
        result["register"] = acl.aclrtHostRegisterV2(address, SIZE, flags)
        if result["register"] == 0:
            try:
                result["getPointer"] = acl.aclrtHostGetDevicePointer(address, c.byref(device), 0)
                result["mapped"] = bool(device.value)
            finally:
                result["unregister"] = acl.aclrtHostUnregister(address)
    finally:
        result["free"] = acl.aclrtFreeHost(allocated)
    return result


def inside():
    acl = api()
    init = acl.aclInit(None)
    if init:
        sys.exit(f"aclInit={init}")
    try:
        rc = acl.aclrtSetDevice(0)
        if rc:
            sys.exit(f"aclrtSetDevice={rc}")
        for label, flags in (("wheel", MAPPED | PINNED), ("mapped_only", MAPPED)):
            result = sample(acl, flags)
            print(label, json.dumps(result), flush=True)
            if result.get("free") != 0 or result.get("unregister", 0):
                sys.exit("allocation or cleanup failed")
    finally:
        print("aclFinalize", acl.aclFinalize(), flush=True)


def command(folder):
    image = (folder / "image-id.txt").read_text().strip()
    allocation = (folder / "physical-npus.txt").read_text().strip()
    if not re.fullmatch("sha256:[a-f0-9]{64}", image) or not re.fullmatch(r"\d+(,\d+)*", allocation):
        raise ValueError("Invalid prior image or device allocation")
    device = allocation.split(",")[0]
    args = ["docker", "run", "--rm", "-i", "--network", "none",
            "--device", "/dev/davinci" + device, "--device", "/dev/davinci_manager",
            "--device", "/dev/hisi_hdc", "-e", "ASCEND_RT_VISIBLE_DEVICES=0",
            "-v", "/usr/local/Ascend/driver:/usr/local/Ascend/driver:ro"]
    for name in ("/dev/devmm_svm", "/dev/uburma", "/dev/ummu"):
        if Path(name).exists():
            args.extend(["--device", name])
    for name in ("/usr/local/dcmi", "/usr/local/bin/npu-smi", "/etc/hccn.conf"):
        if Path(name).exists():
            args.extend(["-v", f"{name}:{name}:ro"])
    return args + ["--entrypoint", "python3", image, "-u", "-", "--inside"]


if __name__ == "__main__":
    if sys.argv[1:] == ["--inside"]:
        inside()
    elif len(sys.argv) == 2:
        cmd = command(Path(sys.argv[1]))
        print("PROBE", cmd[7], cmd[-4], flush=True)
        sys.exit(subprocess.run(cmd, input=Path(__file__).read_bytes()).returncode)
    else:
        sys.exit("Usage: python3 host_register_probe.py <daily.xxx>")
