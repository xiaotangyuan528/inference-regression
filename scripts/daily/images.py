"""Resolve immutable Ascend images independently of mutable tags and case resources."""
import argparse
from functools import partial
import json
from pathlib import Path
import re
import subprocess
import sys

import matrix
from host_paths import master_endpoint
from engine_adapters import ENGINES
import connector_adapters
import toolchain

FIXED_TOOLS = Path(__file__).with_name("fixed-tools.sh")


def dependencies(image, case, interface, *, prepared=True, require_performance=False):
    modules = ["torch", "torch_npu", "yaml", "venv", "pip"]
    modules.extend(ENGINES[case["engine"]].modules)
    modules.extend(connector_adapters.for_case(case).modules)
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
    if case.get("image_recipe"):
        # The reviewed compatibility layer is specific to v0.30.0. A new base needs a new profile.
        probe += """
from importlib.metadata import version
if version("vllm-ascend").split("+", 1)[0] != "0.30.0":
    sys.exit("The selected A5 image profile requires vllm-ascend 0.30.0")
"""
    # The base probe has no tool layer, device, mount or external network.
    check = 'exec python "$@"'
    if "performance" in case:
        import perf_client
        from perf_plan import CORPUS
        # Joint runs recheck the client at each actual seed. Keep the base engine available for functional IO.
        optional = case["performance"].get("functional", False) and not require_performance
        check = perf_client.image_probe(CORPUS, optional=optional) + check
    if prepared:
        check = (f'daily_tool_pins="{toolchain.versions()}"\n'
                 + FIXED_TOOLS.read_text(encoding="utf-8") + "\n" + check)
    subprocess.run(["docker", "run", "--rm", "--network", "none", "--read-only",
                    "--entrypoint", "/bin/bash", image, "-euc", check, "probe", "-B", "-c",
                    probe, interface or "", *modules],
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


def pinned_spec(spec):
    """Check only the configured reference, without probing or pulling an image."""
    image, source = image_spec(spec)
    if not isinstance(image, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Pin the complete local Docker image ID")
    return image, source


def image_metadata(image, source, *, pull=None):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Pin the complete local Docker image ID")
    command = ["docker", "image", "inspect", image]
    try:
        raw = subprocess.check_output(command, stderr=subprocess.PIPE, timeout=30)
    except subprocess.CalledProcessError as error:
        if not source or b"no such" not in (error.stderr or b"").lower():
            raise ValueError("Cannot inspect pinned Docker image. Check local ID and daemon.") from error
        image_spec({"id": image, "source": source})
        if pull is None:
            subprocess.run(["docker", "pull", source], timeout=1800, check=True, stdout=sys.stderr)
            command = ["docker", "image", "inspect", source]
        else:
            pull(image, source)
        raw = subprocess.check_output(command, timeout=30)
    metadata = json.loads(raw)[0]
    if not isinstance(metadata, dict) or not isinstance(metadata.get("Config"), dict):
        raise ValueError("Invalid Docker inspect result")
    if (metadata["Id"] != image or metadata["Architecture"] != "arm64"
            or metadata.get("Os", "linux") != "linux"):
        raise ValueError("Expected pinned ARM64 image")
    return metadata


class Catalog:
    """Share one pull per immutable image, but probe each engine and connector separately."""

    def __init__(self, *, require_performance=False):
        self.cache = {}
        self.require_performance = require_performance

    def once(self, key, action, *args):
        if key not in self.cache:
            # A timeout or a failed pull must not poison the next isolated case.
            self.cache[key] = action(*args)
        return self.cache[key]

    def prepare(self, image, source, case, interface, *, local_only=False):
        # With other local input failures, inspect only the existing ID. Do not pull or launch a probe.
        if local_only:
            source = None
        metadata = self.once(("image", image, source), image_metadata, image, source)
        labels = metadata["Config"].get("Labels") or {}
        pins = toolchain.read()
        if (not isinstance(labels, dict) or labels.get("kvclient.daily.node") != pins["node"]
                or labels.get("kvclient.daily.dsh") != pins["dsh"]):
            raise ValueError("Expected a prepared daily image. Check the pinned Node and DSH labels.")
        recipe = case.get("image_recipe")
        if labels.get("kvclient.daily.swiglu_recipe") != recipe:
            raise ValueError("镜像兼容层与当前环境和引擎不匹配，请核对 kvclient.daily.swiglu_recipe")
        if "base_image" in case:
            base, _ = pinned_spec(case["base_image"])
            if labels.get("kvclient.daily.base") != base:
                raise ValueError("成品镜像的基础镜像 ID 与当前引擎配置不符")
        spec = connector_adapters.artifact(case)
        if spec.image_label:
            if not interface or labels.get(spec.image_label) != interface:
                raise ValueError("Image Mooncake revision mismatch")
        else:
            interface = None
        key = ("deps", image, case["engine"], case["connector"], interface, recipe,
               "performance" in case, case.get("performance", {}).get("functional", False))
        if not local_only:
            probe = dependencies
            if self.require_performance and "performance" in case:
                probe = partial(dependencies, require_performance=True)
            self.once(key, probe, image, case, interface)
        return image


def prepare_case(cfg, name, catalog):
    alias = cfg["cases"][name]["image"]
    image, source = image_spec(cfg["images"][alias])
    profile = cfg["cases"][name].get("profile") or matrix.plans.definition(name)
    return catalog.prepare(image, source, profile, cfg.get("mooncake_sha"))


def master_case(cfg, name):
    if name in cfg.get("errors", {}):
        return False
    case = cfg.get("cases", {}).get(name, {}).get("profile") or matrix.plans.definition(name)
    return connector_adapters.for_case(case).master == "mooncake"


def probe_master(image):
    probe = ('import os, sys, sysconfig; sys.exit(0 if os.access('
             'sysconfig.get_path("platlib")+"/mooncake/mooncake_master", os.X_OK) else 1)')
    subprocess.run(["docker", "run", "--rm", "--network", "none", "--entrypoint", "python",
                    image, "-c", probe], check=True, timeout=60, stdout=sys.stderr)


def master_image(cfg, catalog):
    for name in matrix.enabled_cases(cfg):
        if not master_case(cfg, name):
            continue
        try:
            image = prepare_case(cfg, name, catalog)
            catalog.once(("master", image), probe_master, image)
            return image
        except (OSError, KeyError, TypeError, IndexError, ValueError, subprocess.SubprocessError) as exc:
            print(f"{name} Master image unavailable: {type(exc).__name__}", file=sys.stderr)
    raise ValueError("No compatible local Master image")


def local_master_port(cfg):
    ports = set()
    for name in matrix.enabled_cases(cfg):
        if not master_case(cfg, name):
            continue
        host, port = master_endpoint(cfg["cases"][name]["mooncake"])
        if host not in {"127.0.0.1", "localhost"}:
            raise ValueError("配置指向外部 Master，不能用本机入口启动。请核对 master_server_address")
        ports.add(port)
    if len(ports) != 1:
        raise ValueError("需要一个本机 Mooncake Master 端口。单独联调时用 --case 指定 Mooncake 用例")
    return ports.pop()


def main():
    # The standalone model probe reuses Catalog without packaging the daily CLI.
    import run_options

    parser = argparse.ArgumentParser(description="Check the configured images without allocating NPUs.")
    parser.add_argument("config", type=Path)
    parser.add_argument("--case", dest="case_id", help="只核对指定用例，不改变每日清单")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--master-image", action="store_true", help="Print only the verified Master image ID")
    group.add_argument("--local-master", action="store_true", help="Print the verified image and local Master port")
    args = parser.parse_args()
    catalog = Catalog()
    try:
        scope = run_options.Selection(cases=(args.case_id,) if args.case_id is not None else ())
        cfg = scope.configure(args.config, args.config.read_bytes())
        if args.master_image or args.local_master:
            if args.case_id in cfg.get("errors", {}):
                raise ValueError(cfg["errors"][args.case_id])
            port = [local_master_port(cfg)] if args.local_master else []
            print(master_image(cfg, catalog), *port)
            return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))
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
