"""Validate the standalone framework download entry points without accessing candidate builds."""
import argparse
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
CONFIG = "config/deployment.json"
RELEASE_TAG = re.compile(r"tc02-a2-[0-9]{8}\.[1-9][0-9]*")
REPOSITORY = r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9][A-Za-z0-9._-]*"
GUIDES = ("README.md", "docs/tc02-download.md", "docs/nightly.md",
          "docs/nightly-wheel.md", "docs/tc02-a5-nightly.md")
LINK = re.compile(r"https://github\.com/" + REPOSITORY
                  + r"/(releases/download|releases/tag|tree|blob)/" + RELEASE_TAG.pattern + r"(?![\w.-])")


def bindings(repo, tag):
    """Only the installer and the two bootstrap scripts contain pre-checkout literals."""
    url = "https://github.com/" + repo
    return {
        "install.py": [(r'^REPOSITORY = "[^"]+"$', f'REPOSITORY = "{repo}"')],
        "deploy/daily/manual-tc02.sh": [
            (r"^repo=https://github.com/[\w./-]+$", "repo=" + url),
            (r"^release_tag=" + RELEASE_TAG.pattern + "$", "release_tag=" + tag)],
        "deploy/daily/download-tc02.sh": [
            (r"^base='https://github.com/[\w./-]+/releases/download/" + RELEASE_TAG.pattern + "'$",
             f"base='{url}/releases/download/{tag}'")],
    }


def synchronize(root=ROOT, *, write=False):
    """Validate every path and marker before rewriting any entry. No network calls."""
    data = json.loads((root / CONFIG).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {"repository", "deployment_tag"}:
        raise ValueError("Unexpected framework download configuration in " + CONFIG)
    repo, tag = data["repository"], data["deployment_tag"]
    if not isinstance(repo, str) or not re.fullmatch(REPOSITORY, repo):
        raise ValueError("Invalid repository in " + CONFIG)
    if not isinstance(tag, str) or not RELEASE_TAG.fullmatch(tag):
        raise ValueError("Invalid deployment_tag in " + CONFIG)
    jobs = bindings(repo, tag)
    changes = {}
    for name in (*jobs, *GUIDES):
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"Unexpected checkout path: {name}")
        original = text = path.read_text(encoding="utf-8")
        if name in GUIDES:
            text, count = LINK.subn(lambda m: f"https://github.com/{repo}/{m[1]}/{tag}", text)
            if not count:
                raise ValueError(f"Missing active deployment URL in {name}")
            # Only inline version labels in the active guides, never historical records.
            text = re.sub(r"(?<=\x60)" + RELEASE_TAG.pattern + r"(?=\x60)", tag, text)
            if set(RELEASE_TAG.findall(text)) != {tag}:
                raise ValueError(f"Unexpected deployment reference in {name}")
        for pattern, value in jobs.get(name, ()):
            text, count = re.subn(pattern, lambda _: value, text, flags=re.MULTILINE)
            if count != 1:
                raise ValueError(f"Missing or ambiguous deployment reference in {name}")
        if original != text:
            changes[path] = text
    if changes and not write:
        raise ValueError("Run python3 scripts/daily/sync_deployment.py --write and review changes to "
                         + ", ".join(str(p.relative_to(root)) for p in changes))
    for path, text in changes.items():
        path.write_bytes(text.encode("utf-8"))
    return len(changes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Update framework download references for review")
    try:
        print("Checked framework deployment links, updated files:", synchronize(write=parser.parse_args().write))
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from None
