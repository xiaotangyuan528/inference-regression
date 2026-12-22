"""Build the read-only A2 Release files from the committed framework and approved ARM64 tools."""
import argparse
import hashlib
import io
import json
import re
from importlib.metadata import distribution
from zipfile import ZipFile, ZipInfo
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import toolchain
import wheel_catalog

RELEASE_TAG = re.compile(r"tc02-a2-[0-9]{8}\.[1-9][0-9]*")
PARSER_SHA = "a39839e08cdc76f859303c6eed20e83b44c83cf5b81e7b6cef71d91abf31a416"


def release_text(content, tag):
    """Point every URL in a release-specific guide or downloader to exactly one kit."""
    if not RELEASE_TAG.fullmatch(tag):
        raise ValueError("Expected a versioned TC-02 release tag")
    source = content.decode("utf-8")
    if len(set(RELEASE_TAG.findall(source))) != 1:
        raise ValueError("Expected one release identity in the download entry")
    return RELEASE_TAG.sub(tag, source).encode("utf-8")


def sha(value):
    h = hashlib.sha256()
    if isinstance(value, bytes):
        h.update(value)
    else:
        with value.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                h.update(chunk)
    return h.hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def parser_zip():
    """Ship deterministic, platform-independent PyYAML sources and license, never a native wheel."""
    package = distribution("PyYAML")
    if package.version != "6.0.3":
        raise ValueError("Install the pinned requirements-daily.txt before packaging")
    out = io.BytesIO()
    with ZipFile(out, "w") as archive:
        for path in sorted(package.files):
            if path.parent.as_posix() == "yaml" and path.suffix == ".py":
                name = path.as_posix()
            elif path.name == "LICENSE":
                name = "PyYAML-LICENSE"
            else:
                continue
            member = ZipInfo(name)
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            archive.writestr(member, path.read_binary().replace(b"\r\n", b"\n"))
    if sha(out.getvalue()) != PARSER_SHA:
        raise ValueError("Unexpected PyYAML sources or license")
    return out.getvalue()


def installer(source, commit, size, digest, pins=None, *, tag=""):
    """The tar cannot contain its own digest. Bind it in the separate Release asset."""
    text = source.decode("utf-8")
    if tag and not RELEASE_TAG.fullmatch(tag):
        raise ValueError("Invalid installer tag")
    for key, value in (("TAG", json.dumps(tag)), ("COMMIT", f'"{commit}"'), ("SIZE", str(size)), ("SHA256", f'"{digest}"'),
                       ("CANDIDATE_PINS", json.dumps(pins or {}, sort_keys=True))):
        text, count = re.subn("^" + key + " = .*?$", f"{key} = {value}", text, flags=re.MULTILINE)
        if count != 1:
            raise ValueError(f"Installer has no unique {key} pin")
    return text.encode("utf-8")


def trial_candidates(content, supplied=None):
    """Independently reviewed manifests. Never learn a TLS exception pin from a download."""
    rows = json.loads(content, object_pairs_hook=toolchain.unique)
    if (set(rows) != {"source_sha", "wheel", "mooncake"}
            or not all(re.fullmatch("[0-9a-f]{40}", sha)
                       for sha in (rows["source_sha"], rows["mooncake"]["store_sha"]))):
        raise ValueError("Invalid trial source lock")
    pins = {}
    for kind in ("wheel", "mooncake"):
        row = rows[kind]
        if (not re.fullmatch(r"\d+\.\d+\.\d+rc\d+", row["version"])
                or not re.fullmatch("[0-9a-f]{64}", row["manifest_sha256"])):
            raise ValueError("Invalid trial version or manifest")
        pins[kind] = row["manifest_sha256"]
    if any(pins.get(k) != v for k, v in (supplied or {}).items()):
        raise ValueError("Candidate pins differ from config/trial-candidates.json")
    return rows["wheel"]["version"], pins


def manual_entry(source, commit, digest, version, manifest, tag):
    """Use exactly the same checked Git bundle as install.py, including for TLS exceptions."""
    text = release_text(source, tag).decode()
    for key, value, pattern in (("rev", commit, "[0-9a-f]{40}"), ("archive_sha", digest, "[0-9a-f]{64}"),
                                ("trial_version", version, r"\d+\.\d+\.\d+rc\d+"),
                                ("wheel_pin", manifest, "[0-9a-f]{64}")):
        if not re.fullmatch(pattern, value) or re.findall("^" + key + "=(.*)$", text, re.M) != [""]:
            raise ValueError("Missing, stale or invalid manual pin " + key)
        text = text.replace("\n" + key + "=\n", "\n" + key + "=" + value + "\n")
    return text.encode()


def framework_template(source):
    # A previous standalone pin inside a new checkout breaks install.py --check on that host.
    template = installer(source, "", 0, "", {})
    if source != template:
        raise ValueError("The framework revision still embeds a previous release. "
                         "Only stamp the standalone install.py in the output directory.")
    return source


def update_kit(output, bundle, commit, manifests):
    """A self-contained, pinned code-only upgrade for sites with the same Docker image and tools."""
    bases = json.loads(git("show", commit + ":config/upgrade-bases.json"))
    if (not isinstance(bases, dict) or not bases or
            any(not RELEASE_TAG.fullmatch(k) or not re.fullmatch("[0-9a-f]{40}", v)
                for k, v in bases.items())):
        raise ValueError("Invalid upgrade base table")
    for base in set(bases.values()):
        git("merge-base", "--is-ancestor", base, commit)
    pins = dict(target=commit, bundle=sha(bundle), bases=sorted(set(bases.values())),
                versions=sorted(wheel_catalog.catalog()), **manifests)
    def entry(name):
        member = ZipInfo(name)
        member.create_system = 3
        member.external_attr = 0o100600 << 16
        return member

    with ZipFile(output / "update-tc02.pyz", "x") as archive:
        archive.writestr(entry("__main__.py"), git("show", commit + ":deploy/daily/update_tc02.py"))
        archive.writestr(entry("pins.json"), json.dumps(pins, sort_keys=True))
        archive.writestr(entry("framework.bundle"), bundle.read_bytes())


def build(offline, output, manifest=None, *, tag, revision, branch=None, mooncake_manifest=None):
    if not RELEASE_TAG.fullmatch(tag) or not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("Use a versioned TC-02 tag and a full commit ID")
    current_branch = git("branch", "--show-current").decode().strip()
    branch = current_branch if branch is None else branch
    manifests = {kind: value for kind, value in (("wheel", manifest), ("mooncake", mooncake_manifest))
                 if value is not None}
    if any(not re.fullmatch("[0-9a-f]{64}", value) for value in manifests.values()):
        raise ValueError("Invalid trusted candidate manifest SHA-256")
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", branch)
            or current_branch != branch or git("status", "--porcelain")):
        raise ValueError("Use a clean " + branch + " checkout")
    commit = git("rev-parse", "HEAD").decode().strip()
    if commit != revision or git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("Kit creation requires a complete checkout at the requested commit")
    version, manifests = trial_candidates(git("show", commit + ":config/trial-candidates.json"), manifests)
    if wheel_catalog.pin(version) != manifests["wheel"]:
        raise ValueError("Inconsistent packaged replay catalog")
    manual = git("show", commit + ":deploy/daily/manual-tc02.sh")
    template = framework_template(git("show", commit + ":install.py"))
    guide = release_text(git("show", commit + ":docs/tc02-download.md"), tag)
    downloader = release_text(git("show", commit + ":deploy/daily/download-tc02.sh"), tag)
    stamp = int(git("show", "-s", "--format=%ct", commit))
    # Only explicitly pinned files are admitted, regardless of the other contents of offline.
    parser = offline / "pyyaml.zip"
    if parser.is_symlink() or (parser.exists() and (not parser.is_file() or parser.stat().st_size > 4 * 1024**2)):
        raise ValueError("Invalid prebuilt PyYAML archive")
    files = {"pyyaml.zip": parser.read_bytes() if parser.exists() else parser_zip()}
    if sha(files["pyyaml.zip"]) != PARSER_SHA:
        raise ValueError("Mismatched PyYAML archive digest")
    pins = toolchain.read()
    for name, expected in toolchain.packages(pins).items():
        path = offline / name
        if path.is_symlink() or not path.is_file() or sha(path) != expected:
            raise ValueError("Missing or mismatched ARM64 tool: " + name)
        files["tools/" + name] = path
    files["tools/dsh.sha256"] = (pins["dsh_sha"] + "\n").encode()
    files["framework-commit.txt"] = (commit + "\n").encode()
    files["framework-branch.txt"] = (branch + "\n").encode("ascii")
    files["install-tc02.sh"] = git("show", commit + ":deploy/daily/install-tc02.sh")
    files["README.md"] = guide
    output.mkdir(parents=True, exist_ok=False)
    archive = output / "tc02-a2.tar"
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "framework.bundle"
        git("-c", "pack.threads=1", "bundle", "create", "--version=2", str(bundle), "refs/heads/" + branch, "HEAD")
        git("bundle", "verify", str(bundle))
        heads = git("bundle", "list-heads", str(bundle)).decode().splitlines()
        if set(heads) != {commit + " HEAD", commit + " refs/heads/" + branch}:
            raise ValueError("Git checkout changed during packaging")
        files[bundle.name] = bundle
        update_kit(output, bundle, commit, manifests)
        files["SHA256SUMS"] = "".join(sha(p) + "  " + k + "\n" for k, p in sorted(files.items())).encode()
        with tarfile.open(archive, "x", format=tarfile.USTAR_FORMAT) as tar:
            for key, value in sorted(files.items()):
                member = tarfile.TarInfo("tc02-a2/" + key)
                member.mode = 0o700 if key.endswith(".sh") else 0o600
                member.size = len(value) if isinstance(value, bytes) else value.stat().st_size
                member.mtime = stamp
                with (io.BytesIO(value) if isinstance(value, bytes) else value.open("rb")) as source:
                    tar.addfile(member, source)
    digest = sha(archive)
    (output / "tc02-a2.tar.sha256").write_bytes((digest + "  tc02-a2.tar\n").encode())
    (output / "tc02-a2.md").write_bytes(files["README.md"])
    entry = installer(template, commit, archive.stat().st_size, digest, manifests, tag=tag)
    (output / "install.py").write_bytes(entry)
    (output / "download-tc02.sh").write_bytes(downloader)
    (output / "manual-tc02.sh").write_bytes(manual_entry(manual, commit, digest, version, manifests["wheel"], tag))
    sums = "".join(sha(path) + "  " + path.name + "\n" for path in sorted(output.iterdir()) if path.is_file())
    (output / "SHA256SUMS").write_bytes(sums.encode("ascii"))
    print(f"COMMIT={commit}\nSHA256={digest}\nRELEASE_FILES={output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("offline", type=Path, help="Local directory of approved tools")
    parser.add_argument("output", type=Path, help="A new directory for release files")
    parser.add_argument("--wheel-manifest-sha256", help="Verified manifest pin for the optional A2 TLS exception")
    parser.add_argument("--mooncake-manifest-sha256", help="Verified plugin manifest pin for the optional A2 TLS exception")
    parser.add_argument("--tag", required=True, help="Versioned kit tag, for example tc02-a2-20261222.1")
    parser.add_argument("--commit", required=True, help="Expected full Git revision at HEAD")
    parser.add_argument("--branch", help="Require this checked-out branch (defaults to the current branch)")
    args = parser.parse_args()
    build(args.offline.resolve(), args.output.resolve(), args.wheel_manifest_sha256, branch=args.branch,
          mooncake_manifest=args.mooncake_manifest_sha256, tag=args.tag, revision=args.commit)
