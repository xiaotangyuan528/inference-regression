"""One trusted GitHub source map for release selection, tagging, consumption and promotion."""
from pathlib import Path
import re

import plans
import artifact_specs

CONFIG = plans.ROOT / "config/sources.json"


def _part(value):
    if (not isinstance(value, str) or not plans.NAME.fullmatch(value) or ".." in value
            or value.endswith((".", ".lock"))):
        raise ValueError("Invalid repository, tag, workflow or ref component in config/sources.json")
    return value


def _branch(value):
    if not isinstance(value, str):
        raise ValueError("Expected branch in config/sources.json")
    for part in value.split("/"):
        _part(part)


KINDS = tuple(artifact_specs.ARTIFACTS)


def _spec(data, kind, path):
    if kind not in KINDS:
        raise ValueError(f"Unknown candidate type {kind}")
    try:
        source = data[kind]
        plans.keys(source, {"repository", "branch", "workflow", "tag_prefix"}, path)
        for field in ("repository", "workflow", "tag_prefix"):
            _part(source[field])
        _branch(source["branch"])
        return source
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"请核对 {path} 的 {kind} 仓库、分支、工作流和标签前缀") from exc


def location(data, name, *, branch=True):
    target = data.get(name)
    if not isinstance(target, dict) or set(target) != ({"repository", "branch"} if branch else {"repository"}):
        raise ValueError(f"Missing trusted source for {name}")
    parts = target["repository"].split("/") if isinstance(target["repository"], str) else []
    if len(parts) != 2:
        raise ValueError(f"Invalid GitHub location for {name}")
    for part in parts:
        _part(part)
    if branch:
        _branch(target["branch"])
    return target


def load(path=CONFIG, *, kinds=KINDS):
    """Full validation by default. A runner loads shared fields, then validates each used source."""
    data = plans.read(Path(path))
    try:
        plans.keys(data, {"upstream", "harness", "store", "owner", "initial_version", *KINDS}, path)
        _part(data["owner"])
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}rc[0-9]+", data["initial_version"]):
            raise ValueError("Invalid initial_version in config/sources.json")
        location(data, "upstream")
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"请核对 {path} 中的上游仓库、分支和候选版本") from exc
    for kind in kinds:
        _spec(data, kind, path)
        if kind == "wheel":
            location(data, "harness")
        if kind == "mooncake":
            location(data, "store", branch=False)
    return data


# Keep one snapshot per process so every group sees the same approved source map.
SOURCES = load(kinds=())
UPSTREAM = "https://github.com/" + SOURCES["upstream"]["repository"] + ".git"
BRANCH = SOURCES["upstream"]["branch"]


def spec(kind):
    return _spec(SOURCES, kind, CONFIG)


def candidate_tag(kind, version):
    return spec(kind)["tag_prefix"] + "-" + version


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", action="store_true")
    print("refs/heads/" + BRANCH if parser.parse_args().ref else UPSTREAM)
