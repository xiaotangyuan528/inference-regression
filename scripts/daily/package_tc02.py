"""Build the read-only A2 Release files from the committed framework and approved ARM64 tools."""
import argparse
import hashlib
import io
from pathlib import Path
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
BRANCH = "codex/kvclient-tc-02"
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


def build(offline, output):
    if git("branch", "--show-current").decode().strip() != BRANCH or git("status", "--porcelain"):
        raise ValueError("Use a clean " + BRANCH + " checkout")
    commit = git("rev-parse", "HEAD").decode().strip()
    stamp = int(git("show", "-s", "--format=%ct", commit))
    # Only explicitly pinned files are admitted, regardless of the other contents of offline.
    files = {}
    for name, expected in TOOLS.items():
        path = offline / name
        if path.is_symlink() or not path.is_file() or sha(path) != expected:
            raise ValueError("Missing or mismatched ARM64 tool: " + name)
        files["tools/" + name] = path
    files["tools/dsh.sha256"] = (TOOLS[DSH] + "\n").encode()
    files["framework-commit.txt"] = (commit + "\n").encode()
    files["install-tc02.sh"] = git("show", commit + ":deploy/daily/install-tc02.sh")
    files["README.md"] = git("show", commit + ":docs/tc02-download.md")
    output.mkdir(parents=True, exist_ok=False)
    archive = output / "tc02-a2.tar"
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "framework.bundle"
        git("bundle", "create", str(bundle), "refs/heads/" + BRANCH, "HEAD")
        git("bundle", "verify", str(bundle))
        heads = git("bundle", "list-heads", str(bundle)).decode().splitlines()
        if set(heads) != {commit + " HEAD", commit + " refs/heads/" + BRANCH}:
            raise ValueError("Git checkout changed during packaging")
        files[bundle.name] = bundle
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
    (output / "download-tc02.sh").write_bytes(git("show", commit + ":deploy/daily/download-tc02.sh"))
    print(f"COMMIT={commit}\nSHA256={digest}\nRELEASE_FILES={output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("offline", type=Path, help="Local directory of approved tools")
    parser.add_argument("output", type=Path, help="A new directory for release files")
    args = parser.parse_args()
    build(args.offline.resolve(), args.output.resolve())
