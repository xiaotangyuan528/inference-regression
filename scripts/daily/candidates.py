"""Prepare independent candidate tags from one official develop snapshot."""
import argparse
import re
import subprocess
import tempfile
from pathlib import Path

SDK = "https://github.com/ModelEngine-Group/unified-cache-management.git"
MC = "https://github.com/nrj868/Mooncake.git"
OWNER = "https://github.com/xiaotangyuan528/"
TARGETS = {
    "wheel": ("unified-cache-management", "codex/kvclient-pinned", "kvclient-ascend-candidate", "kvclient-ascend"),
    "plugin": ("Mooncake", "codex/kvclient-plugin", "kvclient-plugin", "kvclient-mooncake"),
}


def git(*args, cwd=None):
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


def pin(value):
    if not re.fullmatch("[0-9a-f]{40}", value):
        raise ValueError("Expected full lowercase commit SHA")
    return value


def prepare(root, kind, version, source, interface):
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}rc[0-9]+", version):
        raise ValueError("Expected a candidate version like 0.1.0rc5")
    repo, branch, workflow, prefix = TARGETS[kind]
    url = OWNER + repo
    tag = f"{prefix}-{version}"
    if git("ls-remote", url, "refs/tags/" + tag):
        raise ValueError(f"Tag already exists: {repo}/{tag}")
    folder = root / kind
    git("clone", "--depth=1", "--single-branch", "-b", branch, url, str(folder))
    path = folder / ".github/workflows" / (workflow + ".yml")
    text = path.read_text()
    changes = {"SDK_SHA": pin(source)}
    if kind == "plugin":
        changes["MC_SHA"] = pin(interface)
    for key, value in changes.items():
        text, count = re.subn(f"^  {key}: '[0-9a-f]{{40}}'$", f"  {key}: '{value}'", text, flags=re.M)
        if count != 1:
            raise ValueError(f"Missing or ambiguous {key} in {workflow}")
    path.write_bytes(text.encode())
    git("add", str(path), cwd=folder)
    if git("diff", "--cached", "--name-only", cwd=folder):
        git("commit", "-m", f"Pin {tag} to KV Client {source}", cwd=folder)
    return folder, branch, tag, url + "/releases/download/" + tag


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel")
    parser.add_argument("--plugin")
    parser.add_argument("--sdk-sha")
    parser.add_argument("--mc-sha", default="80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c")
    parser.add_argument("--publish", action="store_true", help="Push tags and start GitHub Actions")
    args = parser.parse_args()
    if not (args.wheel or args.plugin):
        parser.error("Select --wheel VERSION and/or --plugin VERSION")
    source = pin(args.sdk_sha or git("ls-remote", "--exit-code", SDK, "refs/heads/develop").split()[0])
    interface = pin(args.mc_sha)
    print(f"export UCM_DAILY_SDK_SHA={source}")
    print(f"export UCM_DAILY_MC_SHA={interface}")
    with tempfile.TemporaryDirectory() as tmp:
        jobs = [prepare(Path(tmp), k, v, source, interface)
                for k, v in (("wheel", args.wheel), ("plugin", args.plugin)) if v]
        for folder, branch, tag, url in jobs:
            if args.publish:
                git("push", "--atomic", "origin", f"HEAD:refs/heads/{branch}", f"HEAD:refs/tags/{tag}", cwd=folder)
            var = "WHEEL" if folder.name == "wheel" else "MOONCAKE"
            print(f"export UCM_DAILY_{var}_BASE={url}")
    if not args.publish:
        print("# Preview only. No remote changes.")


if __name__ == "__main__":
    main()
