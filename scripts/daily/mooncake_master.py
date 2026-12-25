"""Per-consumer host service, shared only by the two engine launches of that consumer."""
from contextlib import contextmanager
import json
import re
import socket
import subprocess
import time
import uuid

import plans
import preflight

ROOT = plans.ROOT
LABEL = "kvclient.daily.master"
MASTER = r'''
master=$(python -c 'import sysconfig; print(sysconfig.get_path("platlib")+"/mooncake/mooncake_master")')
exec "$master" --rpc_address=127.0.0.1 --rpc_port="$1" --enable_metric_reporting=false \
    --metrics_host=127.0.0.1 --metrics_port="$2"
'''


def local_port(*excluded):
    for _ in range(8):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            if port not in excluded:
                return port
    raise ValueError("未能为本次 Master 分配独立回环端口")


def configure(work, spec, avoid_port):
    """Existing station settings are never read or changed."""
    port = local_port(avoid_port)
    settings = plans.read(ROOT / "deploy/daily/mooncake.example.json")
    settings.update(master_server_address=f"127.0.0.1:{port}", global_segment_size=0)
    path = work / "mooncake.json"
    with path.open("x", encoding="utf-8") as stream:
        json.dump(settings, stream, indent=2)
    spec["mooncake"] = str(path)
    return path


def running(cid, owner):
    inspect = ["docker", "container", "inspect", "--format",
               '{{.Id}} {{index .Config.Labels "' + LABEL + '"}} {{.State.Running}}', cid]
    found = subprocess.check_output(inspect, text=True, timeout=15).strip()
    if found not in (f"{cid} {owner} true", f"{cid} {owner} false"):
        raise ValueError("Master 启动失败或归属不符，保留未知容器")
    return found == f"{cid} {owner} true"


def remove(cid, owner, path, receipt):
    running(cid, owner)  # Both stopped and running containers must still have our exact label.
    try:
        with (path.parent / "master.log").open("xb") as out:
            subprocess.run(["docker", "logs", "--tail", "500", cid], stdout=out,
                           stderr=subprocess.STDOUT, timeout=20, check=True)
    except Exception as exc:
        receipt["logError"] = type(exc).__name__
    subprocess.run(["docker", "rm", "--force", cid], stdout=subprocess.DEVNULL, check=True, timeout=45)
    receipt["removed"] = True


@contextmanager
def master(image, path, receipt=None, *, avoid_port=None):
    """No model, card, site edits or fixed ports. Keep the original error when cleanup also fails."""
    addr, port = preflight.master_endpoint(path)
    if addr != "127.0.0.1" or not re.fullmatch("sha256:[a-f0-9]{64}", image):
        raise ValueError("托管 Master 需要本机回环地址和固定镜像 ID")
    if receipt is None:
        receipt = {}
    owner = uuid.uuid4().hex
    # The pinned Store starts its HTTP administration server even when reporting is disabled.
    admin = local_port(port, avoid_port)
    receipt.update(policy="managed", owner=owner, port=port, adminPort=admin, ready=False, removed=False)
    cmd = ["docker", "create", "--label", f"{LABEL}={owner}", "--network", "host",
           "--entrypoint", "/bin/bash", image, "-ec", MASTER, "master", str(port), str(admin)]
    cid = subprocess.check_output(cmd, text=True, timeout=60).strip()
    if not re.fullmatch("[a-f0-9]{64}", cid):
        raise ValueError("创建临时 Master 时未得到完整容器 ID")
    receipt["container"] = cid
    print(f"CASE_MASTER={addr}:{port} CONTAINER={cid}", flush=True)
    failed = True
    try:
        subprocess.run(["docker", "start", cid], check=True, timeout=60, stdout=subprocess.DEVNULL)
        deadline = time.monotonic() + 60
        while running(cid, owner):
            try:
                preflight.master(path)
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(1)
            else:
                if running(cid, owner):
                    receipt["ready"] = True
                    yield
                    if not running(cid, owner):
                        raise ValueError("托管 Master 在用例完成前退出")
                    preflight.master(path)
                    receipt["keptAlive"] = True
                    failed = False
                    return
                break
        raise ValueError(f"临时 Master 启动失败，检查 {path.parent / 'master.log'}")
    finally:
        try:
            remove(cid, owner, path, receipt)
        except Exception as exc:
            receipt["cleanupError"] = type(exc).__name__
            if not failed:
                raise ValueError("未确认托管 Master 释放，未处理其他容器") from exc
