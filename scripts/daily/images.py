"""Resolve immutable Ascend images independently of mutable tags and case resources."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

import matrix
from engine_adapters import ENGINES
from connector_adapters import CONNECTORS

FIXED_TOOLS = Path(__file__).with_name("fixed-tools.sh")


def dependencies(image, case, interface):
    modules = ["torch", "torch_npu", "yaml", "venv", "pip"]
    modules.extend(ENGINES[case["engine"]].modules)
    modules.extend(CONNECTORS[case["connector"]].modules)
    probe = """
import importlib.util, os, sys, shutil, platform, sysconfig
from pathlib import Path
if sys.version_info[:2] != (3, 12) or platform.machine() != "aarch64":
    sys.exit("Expected CPython 3.12 on aarch64")
missing = [name for name in sys.argv[2:] if importlib.util.find_spec(name) is None]
if sys.argv[1]:
    store = Path(sysconfig.get_path("platlib")) / "mooncake"
    if (store / "kvclient-mooncake.commit").read_text().strip() != sys.argv[1]:
        sys.exit("Mooncake Store revision does not match the plugin")
if not os.access("/usr/bin/env", os.X_OK):
    missing.append("/usr/bin/env")
missing += [name for name in ("bash", "git", "timeout", "curl", "sha256sum", "flock", "setsid",
                            "ps", "awk", "grep", "tar", "tee", "realpath")
            if not shutil.which(name)]
if missing:
    sys.exit("Missing dependencies: " + ", ".join(missing))
"""
    check = FIXED_TOOLS.read_text(encoding="utf-8") + '\nexec python "$@"'
    subprocess.run(["docker", "run", "--rm", "--network", "none", "--entrypoint", "/bin/bash",
                    image, "-euc", check, "probe", "-c", probe, interface or "", *modules],
                   timeout=60, check=True, stdout=sys.stderr)


def image_spec(spec):
    if isinstance(spec, str):
        return spec, None
    if not isinstance(spec, dict) or set(spec) != {"id", "source"}:
        raise ValueError("Specify an image ID, or an id/source mapping")
    source = spec["source"]
    # Never pull floating tags. The registry digest and the local image ID are distinct.
    if not isinstance(source, str) or not re.fullmatch(
            r"[a-z0-9][a-z0-9.-]*(?::[0-9]+)?/[a-z0-9][a-z0-9._/-]*@sha256:[0-9a-f]{64}", source):
        raise ValueError("Expected registry/repository@sha256:<64 hex digits>")
    return spec["id"], source


def image_metadata(image, source):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Pin the complete local Docker image ID")
    command = ["docker", "image", "inspect", image]
    try:
        raw = subprocess.check_output(command, stderr=subprocess.PIPE, timeout=30)
    except subprocess.CalledProcessError as error:
        if not source or b"no such" not in (error.stderr or b"").lower():
            raise ValueError("Cannot inspect pinned Docker image. Check local ID and daemon.") from error
        image_spec({"id": image, "source": source})
        subprocess.run(["docker", "pull", source], timeout=1800, check=True, stdout=sys.stderr)
        raw = subprocess.check_output(["docker", "image", "inspect", source], timeout=30)
    metadata = json.loads(raw)[0]
    if not isinstance(metadata, dict) or not isinstance(metadata.get("Config"), dict):
        raise ValueError("Invalid Docker inspect result")
    if (metadata["Id"] != image or metadata["Architecture"] != "arm64"
            or metadata.get("Os", "linux") != "linux"):
        raise ValueError("Expected pinned ARM64 image")
    return metadata


class Catalog:
    """Share one pull per immutable image, but probe each engine and connector separately."""

    def __init__(self):
        self.cache = {}

    def once(self, key, action, *args):
        if key not in self.cache:
            try:
                self.cache[key] = action(*args)
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                self.cache[key] = exc
        value = self.cache[key]
        if isinstance(value, Exception):
            raise value
        return value

    def prepare(self, image, source, case, interface, *, local_only=False):
        # With other local input failures, inspect only the existing ID. Do not pull or launch a probe.
        if local_only:
            source = None
        metadata = self.once(("image", image, source), image_metadata, image, source)
        labels = metadata["Config"].get("Labels") or {}
        if (not isinstance(labels, dict) or labels.get("kvclient.daily.node") != "v24.22.3"
                or labels.get("kvclient.daily.dsh") != "0.2.2-rc.1"):
            raise ValueError("Expected a prepared daily image. Check the pinned Node and DSH labels.")
        if case["connector"] == "mooncake":
            if not interface or labels.get("kvclient.mooncake.commit") != interface:
                raise ValueError("Image Mooncake revision mismatch")
        else:
            interface = None
        key = ("deps", image, case["engine"], case["connector"], interface)
        if not local_only:
            self.once(key, dependencies, image, case, interface)
        return image


def prepare_case(cfg, name, catalog):
    alias = cfg["cases"][name]["image"]
    image, source = image_spec(cfg["images"][alias])
    profile = cfg["cases"][name].get("profile") or matrix.plans.definition(name)
    return catalog.prepare(image, source, profile, cfg.get("mooncake_sha"))


def master_image(cfg, catalog):
    for name in matrix.enabled_cases(cfg):
        if name in cfg.get("errors", {}) or matrix.artifact(name, cfg.get("cases", {}).get(name)) != "mooncake":
            continue
        try:
            image = prepare_case(cfg, name, catalog)
            probe = ('import os, sys, sysconfig; sys.exit(0 if os.access('
                     'sysconfig.get_path("platlib")+"/mooncake/mooncake_master", os.X_OK) else 1)')
            subprocess.run(["docker", "run", "--rm", "--network", "none", "--entrypoint", "python",
                            image, "-c", probe], check=True, timeout=60, stdout=sys.stderr)
            return image
        except (OSError, KeyError, TypeError, IndexError, ValueError, subprocess.SubprocessError) as exc:
            print(f"{name} Master image unavailable: {type(exc).__name__}", file=sys.stderr)
    raise ValueError("No compatible local Master image")


def main():
    parser = argparse.ArgumentParser(description="Check the configured images without allocating NPUs.")
    parser.add_argument("config", type=Path)
    parser.add_argument("--master-image", action="store_true", help="Print only the verified Master image ID")
    args = parser.parse_args()
    cfg = matrix.plans.load(args.config)
    catalog = Catalog()
    if args.master_image:
        print(master_image(cfg, catalog))
        return 0
    result = {}
    for name in matrix.enabled_cases(cfg):
        try:
            image = prepare_case(cfg, name, catalog)
            result[name] = dict(status="ready", image=image)
        except (OSError, KeyError, TypeError, IndexError, ValueError, subprocess.SubprocessError) as exc:
            result[name] = dict(status="incomplete", error=str(exc) if isinstance(exc, ValueError)
                                else type(exc).__name__)
    print(json.dumps(result, indent=2))
    return 0 if all(row["status"] == "ready" for row in result.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
