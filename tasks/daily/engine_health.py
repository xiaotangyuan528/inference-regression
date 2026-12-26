"""Watch only this engine's start log. Never pass raw engine text into the batch report."""
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import stat
import sys
import time


MESSAGES = {
    "triton-aten-standard": "Triton 编译 npu_utils.cpp 失败，ATen 要求 C++20，请核对镜像内 Triton Ascend 和 PyTorch 的配套版本",
    "deepep-missing": "当前 Python 环境缺少 deep_ep，请核对 MoE 通信后端与镜像依赖",
    "vision-moe-backend": "视觉编码器与 MoE 通信后端不兼容，请核对引擎的纯文本加载选项或视觉并行配置",
    "sglang-kernel-symbol": "SGLang 的 libsgl_kernel_npu.so 存在未解析符号，请核对镜像内 torch、torch-npu 和 sgl-kernel-npu 的配套版本",
    "ascend-hybm-load": "CANN E39011，设备加载 cann-hybm-compat.tar.gz 失败，请核对镜像和宿主机驱动的兼容性",
    "ascend-soc-init": "CANN aclInit 507008，获取 SoC 版本失败，请核对镜像入口、CANN 初始化和设备挂载",
    "ascend-runtime-context": "NPU 初始化失败，运行时没有可用的设备上下文，请检查此前的 CANN 和驱动日志",
    "kv-cache-memory": "KV cache memory exhausted during engine startup. KV 缓存分配失败",
    "ascend-host-register": "KV Client 主机内存映射失败，CANN 107000 参数校验错误，请检查锁页标志及设备指针",
    "ascend-host-buffer": "KV Client 初始化传输缓冲区失败，请查看此前的 ascend_buffer.cc 记录",
    "kv-namespace": "UCM 的 kv_ns_ids 配置类型错误，请核对 ucm.yaml 的非空字符串或字符串映射",
    "device-oom": "设备显存分配失败",
    "ascend-triton-swiglu-bf16": "Triton 编译 SwiGLU 时 sigmoid 收到了 BF16，请核对 vLLM-Ascend 修复 #19519",
    "ascend-swiglu-limit": "CANN EZ0026，DequantSwigluQuantV2 的 clamp_limit 必须为正的有限值，请核对 W8A8、MC2 及专家并行配置",
    "ascend-weightnz-config": "CANN EZ1013，未找到 GroupedMatmulSwigluQuantWeightNZ 算子配置，请核对镜像及融合开关",
    "quantization-mismatch": "模型权重量化方式与启动参数冲突",
    "address-in-use": "引擎端口已被占用",
    "worker-died": "引擎 Worker 异常退出",
    "engine-core": "EngineCore 初始化失败",
    "engine-exited": "引擎进程在服务就绪前退出",
    "readiness-timeout": "等待引擎就绪超时",
}
# Restrict early termination to terminal messages. Warnings, allocator statistics and
# generic 'failed' strings are common even during successful starts.
FATAL = re.compile(
    r"(?P<kv>ValueError:\s*(?:No available memory for the cache blocks|"
    r"To serve at least one request with the model.s max seq len))"
    r"|(?P<oom>(?:\b(?:torch\.(?:npu|cuda)\.)?OutOfMemoryError:|"
    r"(?:RuntimeError|MemoryError):\s*(?:NPU|CUDA|GPU) out of memory\b))"
    r"|(?P<swiglu>RuntimeError:\s*call aclnnDequantSwigluQuantV2 failed[^\r\n]{0,250}"
    r"Invalid_Argument\(EZ0026\):\s*Parameter clamp_limit\b)"
    r"|(?P<weightnz>RuntimeError:\s*call aclnnGroupedMatmulSwigluQuantWeightNZ failed"
    r"[^\r\n]{0,320}Config_Error\(EZ1013\))"
    r"|(?P<hostregister>Failed to register host-mapped device memory[^\r\n]{0,180}status=107000\b)"
    r"|(?P<hostbuffer>RuntimeError:\s*-1,\s*failed to allocate host-pinned memory, init transport failed)"
    r"|(?P<namespace>RuntimeError:\s*-50000,\s*kv_ns_ids must be a string or a dictionary of strings)"
    r"|(?P<quant>Quantization method specified in the model config [^\r\n]{1,128}does not match)"
    r"|(?P<port>OSError:\s*\[Errno 98\]\s*Address already in use)"
    r"|(?P<worker>(?:WorkerProc|Worker process|Worker_TP\d+(?:_EP\d+)?)\b[^\r\n]{0,120}?"
    r"(?:died unexpectedly|terminated unexpectedly|failed to start|exited with (?:exit )?code [1-9-]))"
    r"|(?P<core>EngineCore failed to start\.|RuntimeError:\s*Engine core initialization failed\.)", re.I)
CODES = dict(hostregister="ascend-host-register", hostbuffer="ascend-host-buffer",
             namespace="kv-namespace", kv="kv-cache-memory", oom="device-oom", quant="quantization-mismatch",
             swiglu="ascend-swiglu-limit", weightnz="ascend-weightnz-config", port="address-in-use", worker="worker-died", core="engine-core")
KV = re.compile(r"Available KV cache memory:\s*(-?\d{1,6}(?:\.\d{1,6})?)\s*GiB")
SHARDS = re.compile(r"Loading (?:safetensors )?checkpoint shards[^\r\n]{0,256}?\b(\d{1,7})/(\d{1,7})\b", re.I)
BLOCK = 128 * 1024
HYBM_FAILURE = re.compile(r"\bE39011\b[^\r\n]{0,160}Failed to load the package cann-hybm-compat\.tar\.gz\b", re.I)
CONTEXT_FAILURE = re.compile(r"\baclrtGetMemInfo\b[^\r\n]{0,180}\berror code is 107002\b", re.I)
KERNEL_SYMBOL = re.compile(r"\b(?:OS|Import)Error:[^\r\n]{0,320}\blibsgl_kernel_npu\.so:\s*undefined symbol:")
VISION_MOE = re.compile(r"\bValueError:[^\r\n]{0,100}\bvision\b[^\r\n]{0,180}\bMoE A2A requires\b", re.I)
DEEPEP_MISSING = re.compile(r"""\bModuleNotFoundError: No module named ['"]deep_ep['"]""")
TRITON_BUILD = re.compile(r"\bFailed to compile [^\r\n]{0,320}\bnpu_utils\.cpp\b")
ATEN_STANDARD = re.compile(r"#error\s+C\+\+20 or later compatible compiler is required to use ATen\b")
ACL_INIT_UNSUPPORTED = re.compile(r"\baclInit,\s*error code is 507008\b")
SOC_FAILURE = re.compile(r"Failed to obtain the SOC version\b|init SoC version failed\b", re.I)


def bounded_text(path, *, tail=False):
    """Skip non-regular files and avoid following a file symlink in container output."""
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or (info.st_size > BLOCK and not tail):
            return ""
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if tail:
                stream.seek(max(0, info.st_size - BLOCK))
            return stream.read(BLOCK).decode("utf-8", errors="replace")
    except OSError:
        return ""


def diagnose(path, fallback=None):
    """Search a failed run once, across chunks, without relaying arbitrary log text."""
    if fallback not in (None, "worker-died", "engine-core", "engine-exited", "readiness-timeout"):
        return fallback
    flags = set()
    context_failure = False
    acl_unsupported = soc_failure = False
    triton_build = False
    markers = {"ValueError: Expected dtype ['fp16', 'fp32'] but got bf16",
               "swiglu_quant.py", "tl.sigmoid(x1)", "triton.compiler.errors.CompilationError"}
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return fallback
        mode = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, mode), "rb") as stream:
            overlap = ""
            # First 32 MiB plus the separate tail sample cover noisy multi-worker logs.
            for _ in range(256):
                raw = stream.read(BLOCK)
                if not raw:
                    break
                text = overlap + raw.decode("utf-8", errors="replace")
                overlap = text[-512:]
                # The Python error is often printed before the more specific driver
                # error. Neither marker should stop a still-running engine.
                if HYBM_FAILURE.search(text):
                    return "ascend-hybm-load"
                if KERNEL_SYMBOL.search(text):
                    return "sglang-kernel-symbol"
                if VISION_MOE.search(text):
                    return "vision-moe-backend"
                if DEEPEP_MISSING.search(text):
                    return "deepep-missing"
                triton_build |= bool(TRITON_BUILD.search(text))
                if triton_build and ATEN_STANDARD.search(text):
                    return "triton-aten-standard"
                acl_unsupported |= bool(ACL_INIT_UNSUPPORTED.search(text))
                soc_failure |= bool(SOC_FAILURE.search(text))
                if acl_unsupported and soc_failure:
                    return "ascend-soc-init"
                context_failure |= bool(CONTEXT_FAILURE.search(text))
                flags.update(m for m in markers if m in text)
                if flags == markers:
                    return "ascend-triton-swiglu-bf16"
                code = failure_code(text)
                if code and code not in {"engine-core", "worker-died"}:
                    return code
                fallback = fallback or code
    except OSError:
        pass
    return "ascend-runtime-context" if context_failure else fallback


def log_stats(text):
    data = {}
    for done, total in SHARDS.findall(text):
        if int(total) and int(done) <= int(total):
            data.update(shardsLoaded=int(done), shardsTotal=int(total))
    for value in KV.findall(text):
        data["kvAvailableGiB"] = float(value)
    return data


def failure_code(text):
    # Prefer the first specific failure over a controller's generic final exception.
    fallback = None
    for match in FATAL.finditer(text):
        code = CODES[match.lastgroup]
        if code not in {"engine-core", "worker-died"}:
            return code
        fallback = fallback or code
    return fallback


def alive(pid):
    try:
        os.kill(pid, 0)
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[-1].split()[0]
        return state not in ("Z", "X")
    except (OSError, IndexError):
        return False


def ready(port, timeout):
    # No redirects, DNS or proxy environment for a local health check.
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", "/health")
        return conn.getresponse().status == 200
    except (HTTPException, OSError):
        return False
    finally:
        conn.close()


def wait(path, pid, port, seconds):
    deadline = time.monotonic() + seconds
    offset, overlap, stats, fallback = 0, "", {}, None
    while time.monotonic() < deadline:
        previous_failure = fallback
        # Read incremental chunks, including carriage-return progress and split tracebacks.
        if path.is_file():
            with path.open("rb") as stream:
                if path.stat().st_size < offset:
                    offset, overlap = 0, ""
                stream.seek(offset)
                while time.monotonic() < deadline and (chunk := stream.read(BLOCK)):
                    text = overlap + chunk.decode("utf-8", errors="replace")
                    offset += len(chunk)
                    overlap = text[-512:]
                    stats.update(log_stats(text))
                    code = failure_code(text)
                    if code in ("worker-died", "engine-core"):
                        fallback = fallback or code
                    elif code:
                        return code, stats
        # The wrapper often announces a failure just before the traceback. Give it one poll.
        if previous_failure:
            return previous_failure, stats
        if not alive(pid):
            tail = bounded_text(path, tail=True)
            stats.update(log_stats(tail))
            return failure_code(tail) or fallback or "engine-exited", stats
        left = deadline - time.monotonic()
        if not fallback and left > 0 and ready(port, min(2, left)):
            return None, stats
        time.sleep(max(0, min(2, deadline - time.monotonic())))
    return fallback or "readiness-timeout", stats


def main(argv):
    log = Path(argv[0])
    code, stats = wait(log, *map(int, argv[1:]))
    if code is None:
        return 0
    log.with_suffix(".failure.json").write_text(json.dumps(dict(code=code, **stats)) + "\n")
    detail = f" ({stats['kvAvailableGiB']:.2f} GiB)" if "kvAvailableGiB" in stats else ""
    print(f"{MESSAGES[code]}{detail}. See {log}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
