"""A pinned Mooncake Store plus one private Master for an isolated Docker trial."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time
import uuid

import plans
import preflight

ROOT = plans.ROOT
LABEL = "kvclient.trial.master"
MASTER = r'''
master=$(python -c 'import sysconfig; print(sysconfig.get_path("platlib")+"/mooncake/mooncake_master")')
exec "$master" --rpc_address=127.0.0.1 --rpc_port="$1" --enable_metric_reporting=false
'''


def candidate(cfg):
    pin = plans.read(ROOT / "config/trial-candidates.json")["mooncake"]
    if (not re.fullmatch(r"\d+\.\d+\.\d+rc\d+", pin["version"])
            or not re.fullmatch("[a-f0-9]{64}", pin["manifest_sha256"])
            or not re.fullmatch("[a-f0-9]{40}", pin["store_sha"])
            or cfg.get("mooncake_sha") != pin["store_sha"]):
        raise ValueError("Mooncake 插件与指定 Store 接口不一致，请核对 config/trial-candidates.json")
    return pin


def build_store(base, destination, commit):
    """The final image extends the daily tool layer, not a random locally tagged Store."""
    if not re.fullmatch("[a-f0-9]{40}", commit):
        raise ValueError("Invalid Mooncake Store revision")
    source = ROOT / "docker/mooncake"
    with tempfile.TemporaryDirectory() as folder:
        context = Path(folder)
        for name in ("prepare-store.sh", "build-store.sh", "Dockerfile.trial"):
            shutil.copyfile(source / name, context / name)
        roots = b""
        if os.getenv("UCM_CA_BUNDLE"):
            pem = Path(os.environ["UCM_CA_BUNDLE"]).read_bytes()
            roots = b"\n".join(re.findall(
                rb"-----BEGIN CERTIFICATE-----[\r\nA-Za-z0-9+/=]+-----END CERTIFICATE-----", pem)) + b"\n"
            if not roots.strip() or b"PRIVATE KEY" in pem:
                raise ValueError("UCM_CA_BUNDLE 应只包含受信任的公共证书")
        (context / "roots.pem").write_bytes(roots)
        cmd = ["docker", "build", "--network=host", "--build-arg", "ENGINE_IMAGE=" + base,
               "--build-arg", "MC_SHA=" + commit, "--tag", destination]
        # Docker's predefined proxy arguments take values from the environment, outside argv.
        for key in ("http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"):
            if os.environ.get(key):
                cmd.extend(["--build-arg", key])
        subprocess.run([*cmd, "-f", "Dockerfile.trial", "."], cwd=context, timeout=7200, check=True)
    first, child = json.loads(subprocess.check_output(
        ["docker", "image", "inspect", base, destination], timeout=30))
    layers = first["RootFS"]["Layers"]
    if not layers or child["RootFS"]["Layers"][:len(layers)] != layers:
        raise ValueError("Mooncake 镜像未继承指定的每日工具镜像")
    return child["Id"]


def configure(work, spec, avoid_port):
    """Bind the ephemeral service to loopback. Existing station settings are never read or changed."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    if port == avoid_port:
        raise ValueError("临时 Master 端口与推理端口冲突，请重试")
    settings = plans.read(ROOT / "deploy/daily/mooncake.example.json")
    settings.update(master_server_address=f"127.0.0.1:{port}", global_segment_size=0)
    path = work / "mooncake.json"
    with path.open("x", encoding="utf-8") as stream:
        json.dump(settings, stream, indent=2)
    spec["mooncake"] = str(path)
    return path


def active(cid, owner):
    inspect = ["docker", "container", "inspect", "--format",
               '{{.Id}} {{index .Config.Labels "' + LABEL + '"}} {{.State.Running}}', cid]
    return subprocess.check_output(inspect, text=True, timeout=15).strip() == f"{cid} {owner} true"


@contextmanager
def master(image, path):
    """No NPU, fixed names or unrelated services. The daily subprocess is reaped before cleanup."""
    addr, port = preflight.master_endpoint(path)
    if addr != "127.0.0.1":
        raise ValueError("独立试跑只允许本机临时 Master")
    owner = uuid.uuid4().hex
    cmd = ["docker", "create", "--label", f"{LABEL}={owner}", "--network", "host",
           "--entrypoint", "/bin/bash", image, "-ec", MASTER, "master", str(port)]
    cid = subprocess.check_output(cmd, text=True, timeout=60).strip()
    if not re.fullmatch("[a-f0-9]{64}", cid):
        raise ValueError("创建临时 Master 时未得到完整容器 ID")
    print(f"TRIAL_MASTER={addr}:{port} CONTAINER={cid}")
    try:
        subprocess.run(["docker", "start", cid], check=True, timeout=60, stdout=subprocess.DEVNULL)
        deadline = time.monotonic() + 60
        while active(cid, owner):
            try:
                preflight.master(path)
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(1)
            else:
                if active(cid, owner):
                    yield
                    return
                break
        raise ValueError(f"临时 Master 启动失败，检查 {path.parent / 'master.log'}")
    finally:
        try:
            with (path.parent / "master.log").open("xb") as out:
                subprocess.run(["docker", "logs", "--tail", "500", cid],
                               stdout=out, stderr=subprocess.STDOUT, timeout=20)
        finally:
            # Only the immutable, full ID returned by this call's create can be removed.
            subprocess.run(["docker", "rm", "--force", cid], stdout=subprocess.DEVNULL, check=True, timeout=45)
