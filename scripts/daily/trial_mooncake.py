"""A pinned Mooncake Store plus one private Master for an isolated Docker trial."""
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile

import plans
from input_policy import pinned_plugin

ROOT = plans.ROOT


def candidate(cfg):
    return pinned_plugin(cfg)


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
