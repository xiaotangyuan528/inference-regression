"""Check one NPU and the engine runtime without a model, connector or network."""
from pathlib import Path
import re
import subprocess
import uuid

import engine_health


PROBE = """
import hashlib
import os
from pathlib import Path

home = Path(os.getenv("ASCEND_HOME_PATH") or "/usr/local/Ascend/ascend-toolkit/latest").resolve()
print("CANN_HOME=" + str(home))
opp = Path(os.getenv("ASCEND_OPP_PATH") or home / "opp")
package = opp / "vendors/cust/op_impl/aicpu/hybm/kernel/cann-hybm-compat.tar.gz"
try:
    if package.is_file():
        digest = hashlib.sha256()
        with package.open("rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(block)
        print("HYBM_SHA256=" + digest.hexdigest())
except OSError as exc:
    # The hash is diagnostic only. Leave the actual package check to the runtime.
    print("HYBM_DIAGNOSTIC=" + type(exc).__name__)
import torch
import torch_npu
print("TORCH=" + torch.__version__ + " TORCH_NPU=" + torch_npu.__version__)
torch.npu.set_device(0)
free, total = torch.npu.mem_get_info(0)
print(f"HBM_OK free={free} total={total}")
"""
HBM = re.compile(r"^HBM_OK free=([0-9]{1,20}) total=([0-9]{1,20})$", re.M)
IMPORT_PROBE = """
import importlib
from importlib import metadata
import sys

modules = sys.argv[1:]
sys.argv[1:] = []
for package in dict.fromkeys(name.partition(":")[0].split(".")[0] for name in modules):
    try:
        print("DEVICE_PACKAGE=" + package + " " + metadata.version(package))
    except metadata.PackageNotFoundError:
        print("DEVICE_PACKAGE=" + package + " unknown")
for requirement in modules:
    module, _, symbol = requirement.partition(":")
    loaded = importlib.import_module(module)
    if symbol and not callable(getattr(loaded, symbol, None)):
        raise ImportError("Missing callable " + requirement)
    print("DEVICE_IMPORT=ready " + requirement)
"""
TRITON_PROBE = """
from importlib import metadata
from triton.runtime import driver

try:
    print("DEVICE_PACKAGE=triton-ascend " + metadata.version("triton-ascend"))
except metadata.PackageNotFoundError:
    print("DEVICE_PACKAGE=triton-ascend unknown")
# Resolving the actual target builds and loads the Ascend runtime extension.
# Importing Triton alone can succeed even when ATen rejects the compiler flags.
target = driver.active.get_current_target()
if target.backend != "npu":
    raise RuntimeError("Expected the Triton NPU backend")
print("DEVICE_TRITON=ready npu")
"""


def command(image, physical, cidfile, label, *, imports=(), native=False, base=False, triton=False):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image) or not re.fullmatch(r"[0-9]+", physical):
        raise ValueError("设备探测需要固定镜像 ID 和单个物理卡号")
    args = ["docker", "run", "--rm", "--network", "none", "--cidfile", str(cidfile),
            "--label", "kvclient.trial.probe=" + label, "--device", "/dev/davinci" + physical,
            "--device", "/dev/davinci_manager", "--device", "/dev/hisi_hdc",
            "-v", "/usr/local/Ascend/driver:/usr/local/Ascend/driver:ro"]
    for node in ("/dev/devmm_svm", "/dev/uburma", "/dev/ummu"):
        if Path(node).exists():
            args.extend(["--device", node])
    for item in ("/usr/local/dcmi", "/usr/local/bin/npu-smi", "/etc/hccn.conf"):
        if Path(item).exists():
            args.extend(["-v", f"{item}:{item}:ro"])
    # Keep the stock base check. Probe the prepared image through the same Bash
    # and Python as the case, with the initialization supplied by its ENTRYPOINT.
    if native:
        entry = [image, "python3"] if base else [image, "/bin/bash", "-c", 'exec python "$@"', "probe"]
    else:
        entry = ["--entrypoint", "python", image]
    program = PROBE + IMPORT_PROBE if imports else PROBE
    if triton:
        # Unique to the disposable container. Do not reuse a warm host or image cache.
        args.extend(["-e", "TRITON_CACHE_DIR=/tmp/kvclient-probe-" + label])
        program += TRITON_PROBE
    return [*args, *entry, "-B", "-u", "-c", program, *imports]


def cleanup(cidfile, label):
    # A timed-out Docker CLI may leave its container alive. Never match by image or device.
    if not cidfile.is_file():
        return
    cid = cidfile.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", cid):
        return
    result = subprocess.run(["docker", "container", "inspect", "--format",
                             '{{index .Config.Labels "kvclient.trial.probe"}}', cid],
                            capture_output=True, text=True, timeout=15)
    if result.returncode == 0 and result.stdout.strip() == label:
        subprocess.run(["docker", "rm", "--force", cid], check=True, timeout=30)


def probe(work, image, devices, *, imports=(), native=False, base=False, triton=False):
    physical = devices.split(",")[0]
    stem = "base-device-probe" if base else "device-probe"
    log = work / (stem + ".log")
    cidfile = work / (stem + ".cid")
    label = uuid.uuid4().hex
    args = command(image, physical, cidfile, label, imports=imports, native=native, base=base, triton=triton)
    entry = "image" if native else "direct"
    print(f"DEVICE_PROBE=start host={physical} image={image} entry={entry} log={log}", flush=True)
    with log.open("xb") as stream:
        try:
            result = subprocess.run(args, stdout=stream, stderr=subprocess.STDOUT, timeout=180)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            cleanup(cidfile, label)
            if isinstance(exc, KeyboardInterrupt):
                raise
            raise ValueError(f"DEVICE_PROBE=incomplete NPU 初始化超时，日志 {log}") from None
    text = engine_health.bounded_text(log, tail=True)
    for line in text.splitlines():
        if line.startswith(("CANN_HOME=", "HYBM_SHA256=", "HYBM_DIAGNOSTIC=", "TORCH=",
                            "DEVICE_PACKAGE=", "DEVICE_IMPORT=ready ", "DEVICE_TRITON=ready ")):
            print(line[:240])
    samples = HBM.findall(text)
    loaded = re.findall(r"^DEVICE_IMPORT=ready (\S+)$", text, re.M)
    valid_hbm = len(samples) == 1 and 0 < int(samples[0][0]) <= int(samples[0][1])
    jit_ready = not triton or text.splitlines().count("DEVICE_TRITON=ready npu") == 1
    if result.returncode or not valid_hbm or loaded != list(imports) or not jit_ready:
        missing = next((name for name in imports if name not in loaded), None)
        detail = "单卡读取显存失败" if not valid_hbm else "引擎依赖检查未通过"
        if valid_hbm and missing:
            detail = f"单卡显存可读，未完成导入 {missing}"
        elif valid_hbm and not jit_ready:
            detail = "Triton NPU 运行时编译或加载未通过"
        reason = engine_health.MESSAGES.get(engine_health.diagnose(log),
                                            f"{detail}，Docker 退出码 {result.returncode}")
        raise ValueError(f"DEVICE_PROBE=incomplete {reason}。未启动模型，日志 {log}")
    print(f"DEVICE_PROBE=ready host={physical} HBM_OK free={samples[0][0]} total={samples[0][1]} "
          "仅验证单卡初始化，不计入用例通过。")
