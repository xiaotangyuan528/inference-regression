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
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
BRANCH = "codex/kvclient-case-suites"
DSH = "dsh-0.2.2-rc.1-linux-arm64.tar.gz"
TOOLS = {
    DSH: "863073db5c5966d061f45a73a16a607718e6d488a40ef7a267cf93a102425705",
    "node-v24.22.3-linux-arm64.tar.gz": "261af2af250dfd7e9f25cf151d1b2713a0adf8f10a9ad116c4947f68627affe8",
    "wrapt-1.17.2-cp312-cp312-manylinux_2_17_aarch64.manylinux2014_aarch64.whl":
        "5bb1d0dbf99411f3d871deb6faa9aabb9d4e744d67dcaaa05399af89d847a91d",
}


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
    if sha(out.getvalue()) != "a39839e08cdc76f859303c6eed20e83b44c83cf5b81e7b6cef71d91abf31a416":
        raise ValueError("Unexpected PyYAML sources or license")
    return out.getvalue()


def installer(source, commit, size, digest, pins=None):
    """The tar cannot contain its own digest. Bind it in the separate Release asset."""
    text = source.decode("utf-8")
    for key, value in (("COMMIT", f'"{commit}"'), ("SIZE", str(size)), ("SHA256", f'"{digest}"'),
                       ("CANDIDATE_PINS", json.dumps(pins or {}, sort_keys=True))):
        text, count = re.subn("^" + key + " = .*?$", f"{key} = {value}", text, flags=re.MULTILINE)
        if count != 1:
            raise ValueError(f"Installer has no unique {key} pin")
    return text.encode("utf-8")


def framework_template(source):
    # A previous standalone pin inside a new checkout breaks install.py --check on that host.
    template = installer(source, "", 0, "", {})
    if source != template:
        raise ValueError("The framework revision still embeds a previous release. Clear COMMIT, SIZE, SHA256 "
                         "and CANDIDATE_PINS in install.py before creating a new kit.")
    return source


def update_kit(output, bundle, commit, manifests):
    """A self-contained, pinned code-only upgrade for sites with the same Docker image and tools."""
    pins = dict(target=commit, bundle=sha(bundle), **manifests)
    with ZipFile(output / "update-tc02.pyz", "x") as archive:
        archive.writestr(ZipInfo("__main__.py"), git("show", commit + ":deploy/daily/update_tc02.py"))
        archive.writestr(ZipInfo("pins.json"), json.dumps(pins, sort_keys=True))
        archive.writestr(ZipInfo("framework.bundle"), bundle.read_bytes())


def build(offline, output, manifest=None, *, branch=BRANCH, mooncake_manifest=None):
    manifests = {kind: value for kind, value in (("wheel", manifest), ("mooncake", mooncake_manifest))
                 if value is not None}
    if any(not re.fullmatch("[0-9a-f]{64}", value) for value in manifests.values()):
        raise ValueError("Invalid trusted candidate manifest SHA-256")
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", branch)
            or git("branch", "--show-current").decode().strip() != branch or git("status", "--porcelain")):
        raise ValueError("Use a clean " + branch + " checkout")
    commit = git("rev-parse", "HEAD").decode().strip()
    template = framework_template(git("show", commit + ":install.py"))
    stamp = int(git("show", "-s", "--format=%ct", commit))
    # Only explicitly pinned files are admitted, regardless of the other contents of offline.
    files = {"pyyaml.zip": parser_zip()}
    for name, expected in TOOLS.items():
        path = offline / name
        if path.is_symlink() or not path.is_file() or sha(path) != expected:
            raise ValueError("Missing or mismatched ARM64 tool: " + name)
        files["tools/" + name] = path
    files["tools/dsh.sha256"] = (TOOLS[DSH] + "\n").encode()
    files["framework-commit.txt"] = (commit + "\n").encode()
    files["framework-branch.txt"] = (branch + "\n").encode("ascii")
    files["install-tc02.sh"] = git("show", commit + ":deploy/daily/install-tc02.sh")
    files["README.md"] = git("show", commit + ":docs/tc02-download.md")
    output.mkdir(parents=True, exist_ok=False)
    archive = output / "tc02-a2.tar"
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "framework.bundle"
        git("bundle", "create", str(bundle), "refs/heads/" + branch, "HEAD")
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
    entry = installer(template, commit, archive.stat().st_size, digest, manifests)
    (output / "install.py").write_bytes(entry)
    (output / "download-tc02.sh").write_bytes(git("show", commit + ":deploy/daily/download-tc02.sh"))
    sums = "".join(sha(path) + "  " + path.name + "\n" for path in sorted(output.iterdir()) if path.is_file())
    (output / "SHA256SUMS").write_bytes(sums.encode("ascii"))
    print(f"COMMIT={commit}\nSHA256={digest}\nRELEASE_FILES={output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("offline", type=Path, help="Local directory of approved tools")
    parser.add_argument("output", type=Path, help="A new directory for release files")
    parser.add_argument("--wheel-manifest-sha256", help="Verified manifest pin for the optional A2 TLS exception")
    parser.add_argument("--mooncake-manifest-sha256", help="Verified plugin manifest pin for the optional A2 TLS exception")
    parser.add_argument("--branch", default=BRANCH, help="Exact clean branch to include alongside HEAD")
    args = parser.parse_args()
    build(args.offline.resolve(), args.output.resolve(), args.wheel_manifest_sha256, branch=args.branch,
          mooncake_manifest=args.mooncake_manifest_sha256)
