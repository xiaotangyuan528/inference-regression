"""Resolve one immutable release selection before scheduling any cases."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

import candidates as builder
import matrix

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
from download import download, fetch, file_sha256, validate
import artifact_mirror
import artifact_sources
import nightly_wheel
import nightly_contract

ROOT = builder.OWNER


def repository(kind):
    source = artifact_sources.spec(kind)
    return source["repository"], source["tag_prefix"] + "-"


def tags(kind, *, get=None):
    repo, prefix = repository(kind)
    records = builder.public_refs(ROOT + repo, "matching-refs/tags/" + prefix, get=get)
    if not isinstance(records, list) or any(
            not isinstance(row, dict) or not isinstance(row.get("ref"), str)
            or not row["ref"].startswith("refs/tags/" + prefix) for row in records):
        raise ValueError("Unexpected GitHub candidate tags")
    return [row["ref"].removeprefix("refs/tags/") for row in records]


def versions(kind, *, get=None, from_git=False):
    repo, prefix = repository(kind)
    if from_git:
        refs = builder.git_refs(ROOT + repo, "refs/tags/" + prefix + "*")
        available = [ref.removeprefix("refs/tags/") for ref in refs]
    else:
        available = tags(kind, get=get)
    versions = {}
    for tag in available:
        match = re.fullmatch(re.escape(prefix) + r"(\d+)\.(\d+)\.(\d+)rc(\d+)", tag)
        if match:
            versions[tuple(map(int, match.groups()))] = tag[len(prefix):]
    return [versions[key] for key in sorted(versions, reverse=True)]


def release_base(kind, version):
    repo, prefix = repository(kind)
    return ROOT + repo + "/releases/download/" + prefix + version


def read(kind, version, source=None, interface=None, *, get=None):
    base = release_base(kind, version)
    raw = (get or fetch)(base + "/" + kind + "-result.json")
    data = validate(raw, base, kind == "mooncake", source, interface)
    return selection(data, base, hashlib.sha256(raw).hexdigest())


def selection(data, base, lock):
    fields = ("source_sha", "version", "filename", "sha256", "mooncake_sha")
    return dict({k: data[k] for k in fields if k in data},
                base=base, lock=lock)


def candidates(kind):
    for version in versions(kind):
        yield read(kind, version)


def select(names, mc_sha, rows=None):
    result = {}
    kinds = {matrix.artifact(name, (rows or {}).get(name)) for name in names}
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


def verify_local(kind, item, output, *, installed=False):
    """Re-check the exact bytes admitted to a case, including partial daily batches."""
    raw = (output / f"{kind}-result.json").read_bytes()
    data = validate(raw, item["base"], kind == "mooncake", item["source_sha"], item.get("mooncake_sha"))
    if "nightly" in item or data.get("build_type") == "nightly":
        if kind != "wheel" or "nightly" not in item:
            raise ValueError("Missing Nightly release identity")
        nightly_wheel.verify_candidate(item, data)
        sizes = {name: asset["size"] for name, asset in item["nightly"]["assets"].items()}
        if nightly_contract.is_joint(data["tag"]):
            # The full index stays in the batch proof. Recheck all three local files, including derived ones.
            sizes = {data["filename"]: sizes[data["filename"]], "wheel-result.json": len(nightly_wheel.encoded(data)),
                     nightly_contract.SUMS: len(nightly_contract.sums(data))}
        for name, expected_size in sizes.items():
            path = output / ("dist" if name == data["filename"] else ".") / name
            if path.is_symlink() or not path.is_file() or path.stat().st_size != expected_size:
                raise ValueError("Archived Nightly asset missing or size mismatch: " + name)
        sums = output / nightly_contract.SUMS
        if sums.read_bytes() != nightly_contract.sums(data):
            raise ValueError("Archived Nightly SHA256SUMS mismatch")
    if (hashlib.sha256(raw).hexdigest() != item["lock"]
            or any(data[k] != item[k] for k in ("version", "sha256", "filename"))
            or (output / "ucm-commit.txt").read_text().strip() != item["source_sha"]
            or file_sha256(output / "dist" / data["filename"]) != data["sha256"]):
        raise ValueError("Candidate archive, version or source mismatch")
    if installed and "nightly" in item:
        nightly_contract.install_evidence(output, data)


def stage(kind, item, output, source, interface, *, manifest_sha=None, staged=None, mirror=""):
    """Download once on the host before any case is assigned a container."""
    if "nightly" in item:
        if kind != "wheel" or mirror or manifest_sha or staged:
            raise ValueError("Nightly requires a trusted public Wheel")
        tls_verified = nightly_wheel.stage(item, output, source)
        verify_local(kind, item, output)
        return tls_verified
    expected = release_base(kind, item["version"])
    if mirror:
        if manifest_sha or staged or mirror != artifact_mirror.configured({artifact_mirror.KEY: mirror}):
            raise ValueError("Invalid mirror download policy")
        expected = artifact_mirror.base(mirror, kind, item["version"])
    if item["base"] != expected:
        raise ValueError("Unexpected repository or candidate version")
    output.mkdir()
    download(item["base"], output, manifest_sha=manifest_sha, plugin=kind == "mooncake",
             lock=item["lock"], expected_source=source, expected_mc=interface,
             **({"staged": staged, "allow_flat": True} if staged else {}),
             **({"fetcher": artifact_mirror.read} if mirror else {}))
    verify_local(kind, item, output)


def verify_packages(selection):
    """Validate both archives in isolation, without loading ARM64 libraries."""
    import plugin
    for kind, item in selection.items():
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            if "nightly" in item:
                stage(kind, item, output / "wheel", item["source_sha"], "")
                continue
            download(item["base"], output, plugin=kind == "mooncake", lock=item["lock"],
                     expected_source=item["source_sha"], expected_mc=item.get("mooncake_sha"))
            verify_local(kind, item, output)
            if kind == "mooncake":
                plugin.install(output)
                plugin.verify(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Fetch and inspect both packages in temporary storage")
    parser.add_argument("--config", type=Path, default=matrix.plans.DEFAULT)
    args = parser.parse_args()
    if os.environ.get("UCM_CA_BUNDLE"):
        os.environ["GIT_SSL_CAINFO"] = os.environ["SSL_CERT_FILE"] = os.environ["UCM_CA_BUNDLE"]
    cfg = matrix.plans.load(args.config)
    selected = select(matrix.enabled_cases(cfg), cfg.get("mooncake_sha", ""), cfg["cases"])
    print(json.dumps(selected, indent=2))
    if args.verify:
        verify_packages(selected)
        print("CANDIDATE_VERIFICATION_OK")
