"""Resolve one immutable release selection before scheduling any cases."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.request import urlopen

import matrix

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
from download import validate, download

ROOT = "https://github.com/xiaotangyuan528/"
REPOS = {"wheel": ("unified-cache-management", "kvclient-ascend-"),
         "mooncake": ("Mooncake", "kvclient-mooncake-")}


def tags(kind):
    repo, prefix = REPOS[kind]
    data = subprocess.check_output(
        ["git", "-c", "http.sslVerify=true", "ls-remote", "--tags", "--refs", ROOT + repo + ".git", prefix + "*"],
        text=True, timeout=60, env={**{k: v for k, v in os.environ.items()
                                      if k not in ("UCM_DSH_API_KEY", "UCM_XIAOLUBAN_TOKEN")},
                                   "GIT_TERMINAL_PROMPT": "0"})
    return [line.split("/")[-1] for line in data.splitlines()]


def candidates(kind):
    repo, prefix = REPOS[kind]
    versions = {}
    for tag in tags(kind):
        match = re.fullmatch(re.escape(prefix) + r"(\d+)\.(\d+)\.(\d+)rc(\d+)", tag)
        if match:
            versions[tuple(map(int, match.groups()))] = tag
    for key in sorted(versions, reverse=True):
        base = ROOT + repo + "/releases/download/" + versions[key]
        with urlopen(base + "/" + kind + "-result.json", timeout=40) as response:
            raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError("Oversized release manifest")
        data = validate(raw, base, kind == "mooncake")
        fields = ("source_sha", "version", "filename", "sha256", "mooncake_sha")
        yield dict({k: data[k] for k in fields if k in data},
                   base=base, lock=hashlib.sha256(raw).hexdigest())


def select(names, mc_sha):
    result = {}
    kinds = {matrix.artifact(name) for name in names}
    if "mooncake" in kinds and not re.fullmatch("[0-9a-f]{40}", mc_sha):
        raise ValueError("Invalid Mooncake source revision")
    if "wheel" in kinds:
        wheel = next(candidates("wheel"), None)
        if not wheel:
            raise ValueError("No candidate Wheel")
        result["wheel"] = wheel
    if "mooncake" in kinds:
        source = result.get("wheel", {}).get("source_sha")
        for item in candidates("mooncake"):
            if item["mooncake_sha"] == mc_sha and (not source or item["source_sha"] == source):
                result["mooncake"] = item
                break
        else:
            raise ValueError("No plugin matching SDK and configured Mooncake image revision")
    return result


def verify_packages(selection):
    """Validate both archives in isolation, without loading ARM64 libraries."""
    import plugin
    for kind, item in selection.items():
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            download(item["base"], output, plugin=kind == "mooncake", lock=item["lock"],
                     expected_source=item["source_sha"], expected_mc=item.get("mooncake_sha"))
            if kind == "mooncake":
                plugin.install(output)
                plugin.verify(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Fetch and inspect both packages in temporary storage")
    parser.add_argument("--config", type=Path, default=Path(__file__).resolve().parents[2] / "examples/nightly.json")
    args = parser.parse_args()
    if os.environ.get("UCM_CA_BUNDLE"):
        os.environ["GIT_SSL_CAINFO"] = os.environ["SSL_CERT_FILE"] = os.environ["UCM_CA_BUNDLE"]
    selected = select(matrix.IDS, json.loads(args.config.read_text())["mooncake_sha"])
    print(json.dumps(selected, indent=2))
    if args.verify:
        verify_packages(selected)
        print("CANDIDATE_VERIFICATION_OK")
