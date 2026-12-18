"""Opt-in, single-node A2 model diagnostic. Does not issue a daily verdict."""
import argparse
from contextlib import contextmanager, ExitStack
from http.client import HTTPException
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler, Request
import uuid

import images
import preflight
from host_paths import output_paths
import a2_glm52_reference as reference
from a2_weights import PROFILES, checkpoint, find_model

# ARM64 v0.30.0: match the GLM-5.2 test environment by config ID and manifest digest.
IMAGE = "sha256:74224d25260decde6abdd26c6ebc383faadbaf792115631bdbe966793742c4db"
SOURCE = "quay.io/ascend/vllm-ascend@sha256:61584d790fa3668e7c43f0eb50a3e3a86d94b3eed15bce5ac82391ed383df229"
LABEL = "kvclient.a2.probe"
GLM52_ENTRY = """
import vllm_ascend.patch.platform.patch_indexer_kv_dtype
import vllm_ascend.patch.worker.patch_kv_cache_dtype
from vllm.entrypoints.cli.main import main
if __name__ == "__main__":
    main()
"""
PROMPT = (
    "核对账单。按验收数量计价，达到门槛的商品货款享受折扣，运费不打折，最后扣除历史抵扣额。"
    "甲单价24元，验收150件，满140件打九折，运费60元，抵扣180元。"
    "乙单价18元，验收120件，满125件打九五折，运费40元，抵扣200元。"
    "丙单价30元，验收75件，满80件打九二折，免运费，抵扣150元。"
    "仅返回一个 JSON 对象，键为甲、乙、丙、合计，值为最终应付的整数金额，不要解释。"
)
EXPECTED = {"甲": 3120, "乙": 2000, "丙": 2100, "合计": 7220}


def assigned(profile):
    return tuple(map(str, range(PROFILES[profile][-1])))


def answer_ok(text):
    def unique(pairs):
        result = dict(pairs)
        if len(pairs) != len(result):
            raise ValueError("重复字段")
        return result

    if not isinstance(text, str):
        return False
    text = text.rsplit("</think>", 1)[-1].strip()
    fence = re.fullmatch(r"\x60{3}(?:json)?\s*(.*?)\s*\x60{3}", text, re.I | re.S)
    try:
        data = json.loads(fence[1] if fence else text, object_pairs_hook=unique)
    except ValueError:
        return False
    return data == EXPECTED and all(type(v) is int for v in data.values())


def device_check(profile):
    cards = assigned(profile)
    if platform.system() != "Linux" or platform.machine() != "aarch64":
        raise ValueError("启动需要 Linux ARM64 的 A2 宿主机")
    info = subprocess.check_output(["npu-smi", "info"], timeout=30, text=True)
    healthy = set(re.findall(r"\|\s*(\d+)\s+910B\w*\s*\|\s*OK\b", info))
    if not healthy.issuperset(cards):
        raise ValueError(f"910B 设备缺失或不健康 {sorted(set(cards) - healthy)}")
    for dev in [*(f"davinci{i}" for i in cards), "davinci_manager", "devmm_svm", "hisi_hdc"]:
        if not (Path("/dev") / dev).is_char_device():
            raise ValueError(f"缺少设备 /dev/{dev}")
    if not Path("/usr/local/Ascend/driver").is_dir():
        raise ValueError("缺少宿主机昇腾驱动目录")
    return preflight.cards(info, cards, 57000 if profile == "glm52" else 50000)


@contextmanager
def hold_cards(archive, profile):
    import fcntl
    locks = archive / "locks"
    locks.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        for card in assigned(profile):
            handle = stack.enter_context((locks / f"{socket.gethostname()}-npu-{card}.host.lock").open("a"))
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError(f"卡 {card} 已被每日任务锁定") from exc
        yield device_check(profile)


def network():
    # Do not copy the address of a different machine. Leave discovery to the
    # runtime on hosts where iproute2 is unavailable or no unique route exists.
    ip = os.environ.get("HCCL_IF_IP")
    nic = os.environ.get("GLOO_SOCKET_IFNAME")
    if bool(ip) != bool(nic):
        raise ValueError("请同时设置本机 HCCL_IF_IP 和 GLOO_SOCKET_IFNAME，或同时取消设置")
    if not ip:
        try:
            routes = subprocess.check_output(["ip", "-4", "route", "show", "default"], text=True, timeout=5)
            devices = set(re.findall(r"\bdev\s+(\S+)", routes))
            if len(devices) != 1:
                return []
            nic = devices.pop()
            addrs = subprocess.check_output(["ip", "-o", "-4", "addr", "show", "dev", nic, "scope", "global"],
                                             text=True, timeout=5)
            addresses = re.findall(r"\binet\s+([\d.]+)/", addrs)
            if len(addresses) != 1:
                return []
            ip = addresses[0]
        except (OSError, subprocess.SubprocessError):
            return []
    if not re.fullmatch(r"[\w.-]+", nic) or nic not in {n for _, n in socket.if_nameindex()}:
        raise ValueError("GLOO_SOCKET_IFNAME 需要本机网卡名")
    ipaddress.IPv4Address(ip)
    with socket.socket() as sock:
        sock.bind((ip, 0))
    return ["HCCL_IF_IP=" + ip, "GLOO_SOCKET_IFNAME=" + nic]


def docker_args(folder, name, port, profile, reference_args=None):
    cards = assigned(profile)
    args = ["docker", "run", "--rm", "--name", name, "--label", f"{LABEL}={name}",
            "--network", "host", "--shm-size=32g",
            "--mount", f"type=bind,source={folder},target=/models/probe,readonly"]
    for dev in [*(f"davinci{i}" for i in cards), "davinci_manager", "devmm_svm", "hisi_hdc"]:
        args.extend(["--device", f"/dev/{dev}"])
    for path in ("/usr/local/Ascend/driver", "/usr/local/dcmi", "/etc/hccn.conf",
                 "/etc/ascend_install.info", "/usr/local/bin/npu-smi"):
        if Path(path).exists():
            args.extend(["-v", f"{path}:{path}:ro"])
    for item in ("ASCEND_RT_VISIBLE_DEVICES=" + ",".join(cards), "VLLM_WORKER_MULTIPROC_METHOD=spawn",
                 "ASCEND_GLOBAL_RESOURCE_CONFIG={}", "HF_HUB_OFFLINE=1", "TRANSFORMERS_OFFLINE=1",
                 "VLLM_ENGINE_READY_TIMEOUT_S=3600", "VLLM_EXECUTE_MODEL_TIMEOUT_SECONDS=3000", *network()):
        args.extend(["-e", item])
    # The image entrypoint sets up CANN. The model is mounted read-only.
    if reference_args is not None:
        if profile != "glm52":
            raise ValueError("参考运行包仅适用于 GLM-5.2")
        mounts, command, transfer = reference_args
        args.extend([*mounts, IMAGE, *command])
    else:
        args.append(IMAGE)
        args.extend(["python", "-u", "-c", GLM52_ENTRY] if profile == "glm52" else ["vllm"])
    args.extend(["serve", "/models/probe", "--host", "127.0.0.1", "--port", str(port),
                 "--served-model-name", name, "--tensor-parallel-size", str(len(cards)),
                 "--data-parallel-size", "1", "--pipeline-parallel-size", "1",
                 "--enable-expert-parallel", "--quantization", "ascend", "--enforce-eager",
                 "--max-model-len", "4096", "--max-num-seqs", "2", "--max-num-batched-tokens", "1024",
                 "--enable-prefix-caching", "--gpu-memory-utilization", "0.91" if profile == "glm52" else "0.85"])
    if profile == "glm52":
        args.extend(["--block-size", "128", "--kv-cache-dtype", "int8",
                     "--attention-config", '{"indexer_kv_dtype":"bf16"}'])
    else:
        args.extend(["--limit-mm-per-prompt", '{"image":0,"video":0}'])
    if reference_args is not None:
        args.extend(transfer)
    return args


def probe_api(proc, name, port, timeout, report, output):
    url = f"http://127.0.0.1:{port}"
    client = build_opener(ProxyHandler({}))
    started = time.monotonic()
    last_print = -60
    while True:
        if proc.poll() is not None:
            raise ValueError(f"容器提前退出，退出码 {proc.returncode}，请查看 engine.log")
        elapsed = time.monotonic() - started
        if elapsed >= timeout:
            raise TimeoutError("等待模型服务就绪超时")
        if elapsed - last_print >= 60:
            print(f"等待引擎启动，已用 {elapsed:.0f} 秒，日志 {output / 'engine.log'}", flush=True)
            last_print = elapsed
        try:
            with client.open(url + "/health", timeout=4) as response:
                if response.status == 200:
                    with client.open(url + "/v1/models", timeout=8) as models:
                        if name not in [d["id"] for d in json.load(models)["data"]]:
                            raise ValueError("服务模型 ID 与本轮不匹配，终止请求")
                    break
        except (OSError, HTTPException):
            pass
        time.sleep(4)
    report.update(engineReady=True, startupSeconds=round(time.monotonic() - started, 2), phase="inference")
    save_report(output, report)
    print("引擎已就绪，验证模型回答", flush=True)
    prompt = PROMPT
    if "bundle" in report:
        # Use more than one complete 128-token block. Both requests are identical.
        prompt = ("Ascend GLM cache test. This common prefix checks external key value persistence. " * 60
                  + "\n" + PROMPT)
    body = dict(model=name, messages=[dict(role="user", content=prompt)], temperature=0, seed=9,
                max_tokens=1024, chat_template_kwargs={"enable_thinking": False})
    (output / "request.json").write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    report["expected"] = EXPECTED

    def post(path, payload):
        req = Request(url + path, json.dumps(payload).encode(), {"Content-Type": "application/json"})
        with client.open(req, timeout=30 if path == "/reset_prefix_cache" else 600) as reply:
            return json.load(reply)

    def infer(stage):
        save_report(output, report)
        response = post("/v1/chat/completions", body)
        (output / (stage + ".json")).write_text(json.dumps(response, ensure_ascii=False, indent=2),
                                               encoding="utf-8")
        choice = response["choices"][0]
        if choice.get("finish_reason") != "stop" or response.get("model") != name:
            raise ValueError("响应被截断或模型 ID 不匹配")
        report.setdefault("usage", {})[stage] = response.get("usage")
        return answer_ok(choice["message"]["content"])

    if "bundle" in report:
        reference.check_cache(output, report, post, infer)
    else:
        report["answerCorrect"] = infer("response")
    report["phase"] = "answer"


def stop_owned(proc, name):
    # An interrupted foreground Docker client may not have registered its
    # container yet. Never select another service by port or image.
    for attempt in range(11):
        ids = subprocess.check_output(
            ["docker", "ps", "-q", "--no-trunc", "--filter", f"label={LABEL}={name}"],
            text=True, timeout=15).split()
        if ids:
            if len(ids) != 1 or not re.fullmatch("[0-9a-f]{64}", ids[0]):
                raise ValueError("无法唯一确认本轮容器，未执行停止操作")
            subprocess.run(["docker", "stop", "-t", "25", ids[0]], check=True, timeout=45)
            proc.wait(timeout=30)
            return
        if proc.poll() is not None:
            return
        if attempt < 10:
            time.sleep(1)
    raise ValueError(f"无法确认清理状态，请核对本轮容器 {name}")


def run(folder, archive, timeout, output, report):
    report["phase"] = "devices"
    profile = report["profile"]
    device_check(profile)
    report["phase"] = "image"
    print("核对 A2 镜像 v0.30.0，缺失时按摘要拉取", flush=True)
    images.image_metadata(IMAGE, SOURCE)
    report["phase"] = "lock"
    with hold_cards(archive, profile) as free:
        name = "a2-glm-" + uuid.uuid4().hex
        with ExitStack() as stack:
            def reserve_port():
                sock = stack.enter_context(socket.socket())
                sock.bind(("127.0.0.1", 0))
                return sock.getsockname()[1]

            port = reserve_port()
            runtime = None
            if "bundle" in report:
                runtime = reference.configure(report["bundle"], output / "reference",
                                              reserve_port(), reserve_port(), GLM52_ENTRY)
            args = docker_args(folder, name, port, profile, runtime)
        report.update(phase="start", port=port, container=name, freeHBMmb=free, command=args)
        save_report(output, report)
        with (output / "engine.log").open("wb") as log:
            proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                probe_api(proc, name, port, timeout, report, output)
            finally:
                report["cleanup"] = "unconfirmed"
                failure = sys.exc_info()[0]
                try:
                    stop_owned(proc, name)
                    report["cleanup"] = "stopped"
                except (ValueError, OSError, subprocess.SubprocessError) as error:
                    report["cleanupError"] = str(error)
                    if failure is None:
                        raise


def save_report(output, report):
    temp = output / "probe.tmp"
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(output / "probe.json")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=tuple(PROFILES), default="glm52",
                        help="GLM-5.2 W4A8C8 TP8 或 GLM-5.3-Flash W4A8 TP4 / W8A8 TP8")
    parser.add_argument("--model", help="包含 config.json 的权重目录，默认查找常用路径")
    parser.add_argument("--bundle", type=Path, help="可选，指定已解压且可信的 GLM-5.2 ABI 配套运行目录")
    parser.add_argument("--run", action="store_true", help="使用已分配的 0–7 号卡（flash4 用 0–3）启动模型并验证回答")
    parser.add_argument("--timeout", type=int, default=3600, help="等待引擎就绪的秒数")
    parser.add_argument("--output", type=Path, help="预检日志根目录")
    args = parser.parse_args(argv)
    if args.bundle and args.profile != "glm52":
        parser.error("--bundle 仅适用于 glm52")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    old_mask = os.umask(0o077)
    try:
        return execute(args)
    except OSError as error:
        print(f"无法创建或写入预检报告 {error}", file=sys.stderr)
        return 2
    finally:
        os.umask(old_mask)


def execute(args):
    root = Path(output_paths(os.environ)["UCM_DOCKER_WORK_ROOT"])
    archive = Path(os.environ.get("UCM_DAILY_ARCHIVE", root / "reports/ucm-daily")).resolve()
    parent = args.output or (archive.parent / "model-probes" if args.run else Path("runs/model-probes"))
    parent.mkdir(exist_ok=True, parents=True)
    output = Path(tempfile.mkdtemp(dir=parent, prefix="a2-glm-")).resolve()
    print(f"PROBE_DIR={output}", flush=True)
    report = dict(kind="model-only", phase="checkpoint", status="incomplete", image=IMAGE, source=SOURCE,
                  profile=args.profile, engineReady=False, cacheTested=False, engineRestarted=False,
                  dailyAcceptance=False)
    rc = 2
    try:
        if args.bundle:
            report.update(kind="glm52-local-reset", phase="bundle", externalReadObserved=False)
            bundle = args.bundle.resolve(strict=True)
            report.update(bundle=str(bundle), versions=reference.validate_bundle(bundle), phase="checkpoint")
        folder = find_model(args.profile, args.model)
        report.update(checkpoint(folder, args.profile))
        print(f"权重索引对应文件 {report['indexedBytes'] / 2**30:.2f} GiB，目录 {folder}", flush=True)
        if args.run:
            run(folder, archive, args.timeout, output, report)
            if not report["engineReady"] or (args.bundle and not (
                    report["prefixReset"] and report["externalReadObserved"])):
                raise ValueError("缺少本轮引擎或回读证据")
            report["status"] = "passed" if report["answerCorrect"] else "failed"
            rc = 0 if report["answerCorrect"] else 1
        else:
            report["status"] = "checkpoint_checked"
            rc = 0
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, HTTPException,
            subprocess.SubprocessError, KeyboardInterrupt) as exc:
        report["error"] = str(exc) or type(exc).__name__
        print(report["error"], file=sys.stderr)
    save_report(output, report)
    label = "GLM52_LOCAL_RESET" if args.bundle else "MODEL_ONLY"
    print(f"{label}={report['status']} CACHE_TESTED={str(report['cacheTested']).lower()} "
          "ENGINE_RESTARTED=false DAILY_ACCEPTANCE=false", flush=True)
    return rc


if __name__ == "__main__":
    def interrupt(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupt)
    sys.exit(main())
