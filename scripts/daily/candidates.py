"""Prepare independent candidate tags from one official develop snapshot."""
import argparse
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
from download import fetch

from artifact_sources import BRANCH, SOURCES, UPSTREAM, spec
import plans
import artifact_specs

SDK = UPSTREAM
# Only the explicit publisher CLI can opt into the operator's authenticated Git client.
# Missing service credentials must never be interpreted as permission to use it.
LOCAL_GIT = object()
OWNER = "https://github.com/" + SOURCES["owner"] + "/"
BUILD_KINDS = {item.slot: item.kind for item in artifact_specs.ARTIFACTS.values()}


def target(kind):
    source = spec(BUILD_KINDS[kind])
    return tuple(source[key] for key in ("repository", "branch", "workflow", "tag_prefix"))


def git(*args, cwd=None, secret=None):
    # No production keys, interactive prompts or credentials in repository URLs/arguments.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("UCM_", "GITHUB_", "GH_", "GIT_TRACE"))}
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    options = ["-c", "http.sslVerify=true"]
    if secret:
        env["KVCLIENT_GIT_AUTH"] = secret
        helper = ('!f() { if test "$1" = get; then printf "username=x-access-token\\npassword=%s\\n" '
                  '"$KVCLIENT_GIT_AUTH"; fi; }; f')
        options += ["-c", "credential.helper=", "-c", "credential.helper=" + helper]
    return subprocess.check_output(["git", *options, *args], cwd=cwd, text=True, env=env,
                                   timeout=180, stderr=subprocess.PIPE).strip()


def read_token(filename):
    if not filename:
        raise ValueError("Host GitHub credential file is missing")
    path = Path(filename)
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("Expected an absolute regular credential file")
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("Restrict credential file permissions to the service user")
    token = path.read_text(encoding="utf-8").strip()
    if not token or not token.isascii() or not token.isprintable() or " " in token:
        raise ValueError("Invalid GitHub credential file")
    return token


def public_refs(repo, endpoint, *, get=None):
    """Read public GitHub metadata with GET only. No Git transport or repository credentials."""
    path = repo.removeprefix("https://github.com/").removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", path):
        raise ValueError("Expected a public GitHub repository")
    url = f"https://api.github.com/repos/{path}/git/{endpoint}"
    return json.loads((get or fetch)(url, limit=8 * 1024 * 1024))


def git_refs(repo, pattern):
    """The blue publisher already has Git. It does not need GitHub REST for branch/tag discovery."""
    lines = git("ls-remote", "--refs", repo, pattern).splitlines()
    refs = {}
    for line in lines:
        sha, separator, ref = line.partition("\t")
        valid = ref.startswith(pattern[:-1]) if pattern.endswith("*") else ref == pattern
        if not separator or not valid or ref in refs:
            raise ValueError("Unexpected git reference")
        refs[ref] = pin(sha)
    return refs


def develop(*, get=None, from_git=False):
    if from_git:
        ref = "refs/heads/" + BRANCH
        return git_refs(SDK, ref)[ref]
    data = public_refs(SDK, "ref/heads/" + BRANCH, get=get)
    if (not isinstance(data, dict) or data.get("ref") != "refs/heads/" + BRANCH
            or not isinstance(data.get("object"), dict) or data["object"].get("type") != "commit"):
        raise ValueError("Unexpected upstream branch reference")
    return pin(data["object"].get("sha") or "")


def pin(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{40}", value):
        raise ValueError("Expected full lowercase commit SHA")
    return value


def prepare(root, kind, version, source, interface):
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}rc[0-9]+", version):
        raise ValueError("Expected a candidate version like 0.1.0rc5")
    repo, branch, workflow, prefix = target(kind)
    url = OWNER + repo
    tag = f"{prefix}-{version}"
    if git("ls-remote", url, "refs/tags/" + tag):
        raise ValueError(f"Tag already exists: {repo}/{tag}")
    folder = root / kind
    git("clone", "--depth=1", "--no-tags", "--single-branch", "-b", branch, url, str(folder))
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
        git("-c", "user.name=KV Client daily", "-c", "user.email=kvclient-daily@localhost",
            "commit", "-m", f"Pin {tag} to KV Client {source}", cwd=folder)
    return folder, branch, tag, url + "/releases/download/" + tag


def push(folder, branch, tag, secret=None):
    git("push", "--atomic", "origin", f"HEAD:refs/heads/{branch}", f"HEAD:refs/tags/{tag}",
        cwd=folder, secret=secret)


def trigger(kind, version, source, interface, credential):
    """One independent push, using the same pinning rules as the manual CLI."""
    secret = None if credential is LOCAL_GIT else read_token(credential)
    with tempfile.TemporaryDirectory() as tmp:
        folder, branch, tag, _ = prepare(Path(tmp), artifact_specs.get(kind).slot,
                                         version, source, interface)
        push(folder, branch, tag, secret)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel")
    parser.add_argument("--plugin")
    parser.add_argument("--sdk-sha")
    parser.add_argument("--mc-sha", default=plans.read(plans.DEFAULT)["mooncake_sha"])
    parser.add_argument("--publish", action="store_true", help="Push tags and start GitHub Actions")
    args = parser.parse_args()
    if not (args.wheel or args.plugin):
        parser.error("Select --wheel VERSION and/or --plugin VERSION")
    source = pin(args.sdk_sha) if args.sdk_sha else develop()
    interface = pin(args.mc_sha)
    print(f"export UCM_DAILY_SDK_SHA={source}")
    print(f"export UCM_DAILY_MC_SHA={interface}")
    with tempfile.TemporaryDirectory() as tmp:
        jobs = [prepare(Path(tmp), k, v, source, interface)
                for k, v in (("wheel", args.wheel), ("plugin", args.plugin)) if v]
        for folder, branch, tag, url in jobs:
            if args.publish:
                push(folder, branch, tag)
            var = "WHEEL" if folder.name == "wheel" else "MOONCAKE"
            print(f"export UCM_DAILY_{var}_BASE={url}")
    if not args.publish:
        print("# Preview only. No remote changes.")


if __name__ == "__main__":
    main()
