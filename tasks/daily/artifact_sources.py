"""One trusted GitHub source map for release selection, tagging, consumption and promotion."""
from pathlib import Path
import re

import plans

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


def load(path=CONFIG):
    data = plans.read(Path(path))
    try:
        plans.keys(data, {"upstream", "owner", "initial_version", "wheel", "mooncake"}, path)
        _part(data["owner"])
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}rc[0-9]+", data["initial_version"]):
            raise ValueError("Invalid initial_version in config/sources.json")
        source = data["upstream"]
        plans.keys(source, {"repository", "branch"}, path)
        owner, repo = source["repository"].split("/")
        _part(owner)
        _part(repo)
        _branch(source["branch"])
        for kind in ("wheel", "mooncake"):
            spec = data[kind]
            plans.keys(spec, {"repository", "branch", "workflow", "tag_prefix"}, path)
            for field in ("repository", "workflow", "tag_prefix"):
                _part(spec[field])
            _branch(spec["branch"])
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"请核对 {path} 中的上游仓库、分支、候选版本、工作流和标签前缀") from exc
    return data


SOURCES = load()
UPSTREAM = "https://github.com/" + SOURCES["upstream"]["repository"] + ".git"
BRANCH = SOURCES["upstream"]["branch"]


def candidate_tag(kind, version):
    return SOURCES[kind]["tag_prefix"] + "-" + version


if __name__ == "__main__":
    print(UPSTREAM)
