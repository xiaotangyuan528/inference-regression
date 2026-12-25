"""Download a pinned candidate and publish only verified local handoffs."""
import hashlib
from http.client import IncompleteRead, RemoteDisconnected
import json
import os
import re
import shutil
import ssl
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile

from artifact_sources import candidate_tag
import artifact_specs
import nightly_contract
from connector_adapters import input_artifact

LIBRARIES = {"libasustore.so", "libkv_client.so", "libkv_transport.so"}


def transient(error):
    if isinstance(error, HTTPError):
        return error.code in {408, 429, 500, 502, 503, 504}
    if isinstance(error, URLError):
        error = error.reason
    return isinstance(error, (TimeoutError, ConnectionError, IncompleteRead, RemoteDisconnected))


def fetch(url, *, target=None, options=None, plugin=False, limit=65536, opener=None, max_bytes=None):
    """GET a fixed release asset. Discard partial bytes before a bounded retry."""
    name = url.rsplit("/", 1)[-1]
    for attempt in range(1, 4):
        try:
            with (opener or urlopen)(url, timeout=45, **(options or {})) as response:
                if (options or max_bytes or urlsplit(url).scheme == "https") and urlsplit(getattr(response, "url", url)).scheme != "https":
                    raise ValueError("Expected an HTTPS download")
                length = getattr(response, "headers", {}).get("Content-Length")
                if target is None:
                    value = response.read(limit + 1)
                    size = len(value)
                    if size > limit:
                        raise ValueError("Candidate manifest is too large" if limit == 65536
                                         else "GitHub reference list is too large")
                else:
                    digest = hashlib.sha256()
                    with target.open("wb") as stream:
                        while chunk := response.read(1024 * 1024):
                            if plugin and stream.tell() + len(chunk) > 128 * 1024 * 1024:
                                raise ValueError("Plugin download is too large")
                            if max_bytes is not None and stream.tell() + len(chunk) > max_bytes:
                                raise ValueError("Wheel exceeds published size")
                            digest.update(chunk)
                            stream.write(chunk)
                        size = stream.tell()
                    value = digest.hexdigest()
                if length is not None and size != int(length):
                    raise IncompleteRead(b"", int(length) - size)
                return value
        except (OSError, IncompleteRead) as exc:
            # Python 3.9 HTTPError has no closeable wrapper when the response body is absent.
            if isinstance(exc, HTTPError) and exc.fp is not None:
                exc.close()
            # The Nightly caller owns GitHub API cooldowns, including X-RateLimit-Reset.
            if (isinstance(exc, HTTPError) and exc.code == 429
                    and urlsplit(url).hostname == "api.github.com"):
                raise
            if attempt == 3 or not transient(exc):
                raise
            delay = 2 ** attempt
            if isinstance(exc, HTTPError):
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                if retry_after:
                    if not retry_after.isdigit() or int(retry_after) > 60:
                        raise
                    delay = max(int(retry_after), delay)
            print(f"Retrying {name} after {type(exc).__name__} in {delay}s "
                  f"(attempt {attempt + 1}/3)", file=sys.stderr, flush=True)
            time.sleep(delay)


def validate(raw, base, plugin=False, expected_source=None, expected_mc=None):
    url = urlsplit(base)
    manifest = nightly_contract.decode(raw)
    filename, digest, commit, version = (
        manifest["filename"], manifest["sha256"], manifest["source_sha"], manifest["version"]
    )
    if expected_source and commit != expected_source:
        raise ValueError("Unexpected KV Client source commit")
    if not plugin and (manifest.get("build_type") == "nightly" or manifest.get("schema_version") == 2):
        return nightly_contract.validate(manifest, base)
    if plugin:
        if (not re.fullmatch("[0-9a-f]{40}", manifest.get("mooncake_sha", ""))
                or (expected_mc and manifest["mooncake_sha"] != expected_mc)
                or manifest.get("platform") != "linux_aarch64"):
            raise ValueError("Mooncake interface commit or platform mismatch")
    spec = artifact_specs.PLUGIN if plugin else artifact_specs.WHEEL
    tag = candidate_tag(spec.kind, version)
    expected = spec.filename.format(version=version)
    if (manifest.get("platform", "linux_aarch64") != "linux_aarch64"
            or manifest.get("runtime") != "ascend" or manifest.get("backend") != "FAKE"
            or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}rc[0-9]+", version)
            or url.path.rstrip("/").rsplit("/", 1)[-1] != tag or filename != expected
            or not re.fullmatch("[0-9a-f]{64}", digest)
            or not re.fullmatch("[0-9a-f]{40}", commit)):
        raise ValueError("Candidate identity, version, platform or checksum is invalid")
    return manifest


def file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(base, output, manifest_sha=None, *, plugin=False, expected_source=None, expected_mc=None,
             lock=None, staged=None, allow_flat=False, fetcher=None):
    get = fetcher or fetch
    spec = artifact_specs.PLUGIN if plugin else artifact_specs.WHEEL
    label = spec.kind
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
    if staged is None:
        raw = get(base + "/" + spec.manifest, options=options)
    else:
        if manifest_sha is not None or not lock or not expected_source or (plugin and not expected_mc):
            raise ValueError("Staged candidate requires the verified manifest and source pins")
        path = Path(staged) / spec.manifest
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError("Invalid staged candidate manifest")
        raw = path.read_bytes()
    if lock is not None and hashlib.sha256(raw).hexdigest() != lock:
        raise ValueError("Release manifest changed since selection")
    if manifest_sha is not None and hashlib.sha256(raw).hexdigest() != manifest_sha:
        raise ValueError("Candidate manifest SHA-256 mismatch")
    manifest = validate(raw, base, plugin, expected_source, expected_mc)
    filename, digest, commit = (manifest[k] for k in ("filename", "sha256", "source_sha"))
    nightly = not plugin and manifest.get("build_type") == "nightly"
    if nightly:
        if not staged or not lock or not expected_source or manifest_sha:
            raise ValueError("Nightly requires a verified, staged host selection")
        checksum = Path(staged) / nightly_contract.SUMS
        if (checksum.is_symlink() or not checksum.is_file() or checksum.stat().st_size > 65536
                or checksum.read_bytes() != nightly_contract.sums(manifest)):
            raise ValueError("Invalid staged Nightly SHA256SUMS")
    with TemporaryDirectory(dir=output) as directory:
        candidate = Path(directory) / filename
        if staged is None:
            print("Downloading " + filename, file=sys.stderr, flush=True)
            actual = get(base + "/" + filename, target=candidate, options=options, plugin=plugin)
        else:
            print("Verifying batch candidate " + filename, file=sys.stderr, flush=True)
            source = Path(staged) / "dist" / filename
            if allow_flat and not source.parent.exists():
                source = Path(staged) / filename
            if (source.is_symlink() or source.parent.is_symlink() or not source.is_file()
                    or (plugin and source.stat().st_size > 128 * 1024 * 1024)):
                raise ValueError("Invalid staged candidate file")
            shutil.copyfile(source, candidate)
            actual = file_sha256(candidate)
        if actual != digest:
            raise ValueError("Candidate Wheel SHA-256 mismatch" if not plugin else "Plugin SHA-256 mismatch")
        if not plugin:
            try:
                with ZipFile(candidate) as wheel:
                    if nightly:
                        nightly_contract.validate_archive(wheel, manifest)
                    if not LIBRARIES.issubset(name.rsplit("/", 1)[-1] for name in wheel.namelist()):
                        raise ValueError("Candidate Wheel is missing required native libraries")
            except BadZipFile as exc:
                raise ValueError("Invalid candidate Wheel archive") from exc
        dist = output / "dist"
        dist.mkdir()
        candidate.replace(dist / filename)
    (output / f"{label}.sha256").write_text(f"{digest}  dist/{filename}\n", encoding="utf-8")
    (output / "ucm-commit.txt").write_text(commit + "\n", encoding="utf-8")
    (output / spec.manifest).write_bytes(raw)
    if nightly:
        (output / nightly_contract.SUMS).write_bytes(nightly_contract.sums(manifest))
    print(f"Verified {filename} from source {commit}", flush=True)


if __name__ == "__main__":
    try:
        bypass = os.environ.get("UCM_DAILY_INSECURE_DOWNLOADS") == "1"
        pin = os.environ.get("UCM_DAILY_WHEEL_MANIFEST_SHA256", "") if bypass else None
        spec = input_artifact(os.environ.get("UCM_ARTIFACT_KIND"))
        plugin = spec == artifact_specs.PLUGIN
        if plugin and bypass:
            raise ValueError("Plugin downloads require verified TLS")
        base = os.environ[spec.base]
        staged = os.getenv("UCM_STAGED_CANDIDATE")
        if os.getenv("UCM_DAILY_FIXED_IMAGE") == "1" and not staged:
            raise ValueError("Missing read-only batch candidate")
        download(base, Path(os.environ["RUN_OUTPUT"]), pin, plugin=plugin, lock=os.getenv("UCM_RELEASE_LOCK"),
                 staged=staged,
                 expected_source=os.getenv("UCM_DAILY_SDK_SHA"), expected_mc=os.getenv("UCM_DAILY_MC_SHA"))
    except (OSError, ValueError, KeyError) as error:
        print(f"Candidate download failed: {error}", file=sys.stderr)
        raise SystemExit(2) from error
