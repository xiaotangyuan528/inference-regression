"""Download a pinned candidate and publish only verified local handoffs."""
import hashlib
import json
import os
import re
import ssl
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import urlopen
from zipfile import ZipFile

LIBRARIES = {"libasustore.so", "libkv_client.so", "libkv_transport.so"}


def download(base, output, manifest_sha=None):
    options = {}
    if manifest_sha is not None:
        if not re.fullmatch(r"[a-f0-9]{64}", manifest_sha):
            raise ValueError("Temporary TLS exception requires a pinned manifest SHA-256")
        options["context"] = ssl._create_unverified_context()
    url = urlsplit(base)
    if (url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None
            or url.query or url.fragment):
        raise ValueError("Provide an HTTPS candidate asset directory without credentials, query or fragment")
    base = base.rstrip("/")
    with urlopen(base + "/wheel-result.json", timeout=60, **options) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError("Candidate manifest is too large")
    if manifest_sha is not None and hashlib.sha256(raw).hexdigest() != manifest_sha:
        raise ValueError("Candidate manifest SHA-256 mismatch")
    manifest = json.loads(raw)
    filename, digest, commit, version = (
        manifest["filename"], manifest["sha256"], manifest["source_sha"], manifest["version"]
    )
    if (manifest.get("runtime") != "ascend" or manifest.get("backend") != "FAKE"
            or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}rc[0-9]+", version)
            or url.path.rstrip("/").rsplit("/", 1)[-1] != "kvclient-ascend-" + version
            or not re.fullmatch(r"uc_manager_kvclient_fake-" + re.escape(version) + r"-cp312-cp312-linux_aarch64\.whl", filename)
            or not re.fullmatch("[0-9a-f]{64}", digest)
            or not re.fullmatch("[0-9a-f]{40}", commit)):
        raise ValueError("Candidate identity, version, platform or checksum is invalid")
    with TemporaryDirectory(dir=output) as directory:
        candidate = Path(directory) / filename
        downloaded = hashlib.sha256()
        with urlopen(base + "/" + filename, timeout=120, **options) as response, candidate.open("wb") as target:
            while chunk := response.read(1024 * 1024):
                downloaded.update(chunk)
                target.write(chunk)
        if downloaded.hexdigest() != digest:
            raise ValueError("Candidate Wheel SHA-256 mismatch")
        with ZipFile(candidate) as wheel:
            if not LIBRARIES <= {name.rsplit("/", 1)[-1] for name in wheel.namelist()}:
                raise ValueError("Candidate Wheel is missing required native libraries")
        dist = output / "dist"
        dist.mkdir()
        candidate.replace(dist / filename)
    (output / "wheel.sha256").write_text(f"{digest}  dist/{filename}\n", encoding="utf-8")
    (output / "ucm-commit.txt").write_text(commit + "\n", encoding="utf-8")
    (output / "wheel-result.json").write_bytes(raw)
    print(f"Verified {filename} from source {commit}", flush=True)


if __name__ == "__main__":
    try:
        bypass = os.environ.get("UCM_DAILY_INSECURE_DOWNLOADS") == "1"
        pin = os.environ.get("UCM_DAILY_WHEEL_MANIFEST_SHA256", "") if bypass else None
        download(os.environ["UCM_DAILY_WHEEL_BASE"], Path(os.environ["RUN_OUTPUT"]), pin)
    except (OSError, ValueError, KeyError) as error:
        print(f"Candidate download failed: {error}", file=sys.stderr)
        raise SystemExit(2) from error
