"""Check or regenerate the few static GitHub references needed before the checkout exists."""
import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tasks/daily"))
import artifact_sources


def bindings(sources, *, store=True):
    """Literals keep the GitHub repository guard effective before any code is checked out."""
    harness = sources["harness"]
    repo = harness["repository"]
    url = "https://github.com/" + repo
    wheel = sources["wheel"]
    tag = wheel["tag_prefix"] + "-${{ inputs.version }}"
    job = wheel["workflow"]
    jobs = {
        "install.py": [(r'^REPOSITORY = "[^"]+"$', f'REPOSITORY = "{repo}"')],
        "deploy/daily/manual-tc02.sh": [(r"^repo=https://github.com/[\w./-]+$", "repo=" + url)],
        "deploy/daily/download-tc02.sh": [
            (r"^base='https://github.com/[\w./-]+/releases/download/", f"base='{url}/releases/download/")],
        ".github/workflows/kvclient-wheel-recovery.yml": [
            (r"^run-name: [\w.-]+-\$\{\{ inputs\.version \}\}", "run-name: " + tag),
            (r"^    if: github\.ref == '[^']+' && github\.repository == '[^']+'$",
             f"    if: github.ref == 'refs/heads/{harness['branch']}' && github.repository == '{repo}'"),
            (r"^          repository: [\w./-]+\n          ref: refs/tags/[\w.-]+-\$\{\{ inputs.version \}\}$",
             "          repository: " + sources["owner"] + "/" + wheel["repository"] + "\n          ref: refs/tags/" + tag),
            (r"^          repository: [\w./-]+(?=\n          ref: \$\{\{ inputs.sdk_sha \}\})",
             "          repository: " + sources["upstream"]["repository"]),
            (r"(?<=\s)\.github/workflows/[\w.-]+\.yml$", ".github/workflows/" + job + ".yml"),
            (r"^          name: [\w.-]+$", "          name: " + job),
        ],
    }
    if store:
        jobs["docker/mooncake/build-store.sh"] = [
            (r"(?<=remote add origin )https://github.com/[\w./-]+\.git$",
             "https://github.com/" + sources["store"]["repository"] + ".git")]
    return jobs


def release_guide(content, sources):
    """Only update active kit links. Historical evidence must keep its original owner and commit."""
    harness = "https://github.com/" + sources["harness"]["repository"]
    wheel = "https://github.com/" + sources["owner"] + "/" + sources["wheel"]["repository"]
    content = re.sub(r"https://github\.com/[\w.-]+/[\w.-]+(?=/(?:releases/(?:tag|download)|tree)/tc02-a2-)",
                     harness, content)
    return re.sub(r"(?<=\[候选 Wheel 列表\]\()https://github\.com/[\w.-]+/[\w.-]+(?=/releases\))", wheel, content)


def synchronize(root=ROOT, *, write=False, store=True):
    kinds = ("wheel", "mooncake") if store else ("wheel",)
    sources = artifact_sources.load(root / "config/sources.json", kinds=kinds)
    changes = {}
    for name, rules in bindings(sources, store=store).items():
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"Unexpected checkout path: {name}")
        original = text = path.read_text(encoding="utf-8")
        for pattern, value in rules:
            text, count = re.subn(pattern, lambda _: value, text, flags=re.MULTILINE)
            if count != 1:
                raise ValueError(f"Missing or ambiguous source reference in {name}")
        if original != text:
            changes[path] = text
    guide = root / "docs/tc02-download.md"
    if guide.is_symlink() or not guide.resolve().is_relative_to(root.resolve()):
        raise ValueError("Unexpected deployment guide path")
    original = guide.read_text(encoding="utf-8")
    rewritten = release_guide(original, sources)
    if rewritten != original:
        changes[guide] = rewritten
    if changes and not write:
        raise ValueError("Run python3 scripts/daily/sync_sources.py --write and review changes to "
                         + ", ".join(str(p.relative_to(root)) for p in changes))
    for path, text in changes.items():
        path.write_bytes(text.encode("utf-8"))
    return len(changes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Regenerate tracked literals for review")
    try:
        print("Checked GitHub sources, updated files:", synchronize(write=parser.parse_args().write))
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from None
