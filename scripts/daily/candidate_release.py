"""Blue publisher only. Deliver a checked ARM64 build as a FAKE candidate, never a weekly RC."""
import hashlib
from email.parser import BytesParser
import io
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import candidates
import releases
import download
import artifact_specs
import artifact_sources

HARNESS = artifact_sources.location(candidates.SOURCES, "harness")["repository"]
LIMIT = 64 * 1024**2


def fork():
    return candidates.SOURCES["owner"] + "/" + releases.repository("wheel")[0]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def credentials(repo, source):
    if source is not candidates.LOCAL_GIT:
        return candidates.read_token(source)
    # Only the explicit blue CLI can request the workstation's existing GitHub login.
    result = subprocess.run(
        ["git", "credential", "fill"], text=True, capture_output=True, timeout=45,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"},
        input=f"protocol=https\nhost=github.com\npath={repo}.git\n\n")
    secret = next((s[9:] for s in result.stdout.splitlines() if s.startswith("password=")), None)
    require(result.returncode == 0 and secret, "GitHub login unavailable for blue-side candidate delivery")
    return secret


class Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class DispatchUnavailable(ValueError):
    """GitHub explicitly refused to start the primary. No build was created."""


def dispatch_reason(exc):
    if exc.code != 422:
        return None
    try:
        message = json.loads(exc.read(8192)).get("message")
    except (OSError, ValueError, AttributeError):
        return None
    return {
        "Actions has been disabled for this repository.": "actions-disabled",
        "Workflow does not have 'workflow_dispatch' trigger": "dispatch-not-registered",
    }.get(message) if isinstance(message, str) else None


class GitHub:
    """Allow only repo-local endpoints. Never forward authorization on an artifact redirect."""
    def __init__(self, credential):
        self.credential = credential
        self._tokens = {}
        self._http = urllib.request.build_opener(Direct())

    def __call__(self, repo, path, method="GET", data=None, *, missing=False):
        require(repo in (HARNESS, fork()) and re.fullmatch(r"[\w.-]+/[\w.-]+", repo)
                and path.startswith("/") and ".." not in path, "Unexpected candidate repository or path")
        if repo not in self._tokens:
            self._tokens[repo] = credentials(repo, self.credential)
        upload = isinstance(data, bytes)
        host = "uploads.github.com" if upload else "api.github.com"
        headers = {"User-Agent": "kvclient-candidate", "Accept": "application/vnd.github+json",
                   "Content-Type": "application/octet-stream" if upload else "application/json"}
        request = urllib.request.Request(
            f"https://{host}/repos/{repo}{path}", method=method, headers=headers,
            data=data if data is None or upload else json.dumps(data).encode())
        request.add_unredirected_header("Authorization", "Bearer " + self._tokens[repo])
        try:
            with self._http.open(request, timeout=90) as stream:
                raw = stream.read(LIMIT + 1)
                require(len(raw) <= LIMIT, "Oversized GitHub response")
                if path.endswith("/zip"):
                    return raw
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            with exc:
                if repo == fork() and method == "POST" and path.endswith("/dispatches"):
                    reason = dispatch_reason(exc)
                    if reason:
                        raise DispatchUnavailable(reason) from None
                if missing and exc.code == 404:
                    return None
                if exc.code != 302 or not path.endswith("/zip") or method != "GET":
                    raise
                link = exc.headers["Location"]
            parsed = urllib.parse.urlsplit(link)
            require(parsed.scheme == "https" and (parsed.hostname or "").endswith(
                (".blob.core.windows.net", ".actions.githubusercontent.com", ".githubusercontent.com"))
                and not parsed.username and not parsed.password and not parsed.port,
                "Unexpected artifact location")
            with self._http.open(urllib.request.Request(link), timeout=90) as resp:
                return resp.read(LIMIT + 1)


def validated_files(archive, digest, version, source):
    require(len(archive) <= LIMIT and digest == "sha256:" + sha(archive), "Actions artifact digest mismatch")
    filename = artifact_specs.WHEEL.filename.format(version=version)
    names = {filename, "SHA256SUMS", "wheel-result.json"}
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            require(set(z.namelist()) == names and len(z.namelist()) == len(names)
                    and sum(i.file_size for i in z.infolist()) <= LIMIT, "Unexpected candidate files")
            files = {name: z.read(name) for name in names}
        item = download.validate(files["wheel-result.json"], releases.release_base("wheel", version),
                                 expected_source=source)
        require(item["sha256"] == sha(files[filename]) and
                files["SHA256SUMS"].decode().split() == [item["sha256"], filename],
                "Wheel digest or SHA256SUMS mismatch")
        with zipfile.ZipFile(io.BytesIO(files[filename])) as wheel:
            paths = wheel.namelist()
            require(len(set(paths)) == len(paths) and sum(i.file_size for i in wheel.infolist()) <= 8 * LIMIT
                    and not wheel.testzip(), "Invalid Wheel contents")
            metadata, = [p for p in paths if p.endswith(".dist-info/METADATA")]
            meta = BytesParser().parsebytes(wheel.read(metadata))
            require(meta["Version"] == version and (meta["Name"] or "").lower().replace("_", "-")
                    == "uc-manager-kvclient-fake", "Wrong Wheel distribution or version")
            for lib in download.LIBRARIES:
                path, = [p for p in paths if p.endswith("/" + lib)]
                with wheel.open(path) as f:
                    header = f.read(20)
                require(header[:6] == b"\x7fELF\x02\x01" and header[18:20] == b"\xb7\x00",
                        "Invalid ARM64 library " + lib)
    except (zipfile.BadZipFile, RuntimeError, EOFError) as exc:
        raise ValueError("Invalid Actions archive or Wheel") from exc
    return files


def tag_commit(api, tag):
    ref = api(fork(), "/git/ref/tags/" + tag)
    require(ref["ref"] == "refs/tags/" + tag and ref["object"]["type"] == "commit",
            "Expected immutable candidate commit")
    return candidates.pin(ref["object"]["sha"])


def publish(api, version, source, build, run_id, archive, digest):
    """A partial draft may be resumed. Existing releases and conflicting bytes are immutable."""
    files = validated_files(archive, digest, version, source)
    repo = fork()
    tag = releases.repository("wheel")[1] + version
    require(tag_commit(api, tag) == build, "Candidate tag changed")
    body = (f"ARM64 Ascend FAKE candidate. Hardware acceptance pending.\n\nKV Client source {source}\n\n"
            f"Build files {build}\n\n[Read-only ARM64 build](https://github.com/{HARNESS}/actions/runs/{int(run_id)})"
            f"\n\nWheel manifest SHA-256 {sha(files['wheel-result.json'])}")
    release = api(repo, "/releases/tags/" + tag, missing=True)
    if not release:
        matches = [r for r in api(repo, "/releases?per_page=100") if r["tag_name"] == tag]
        require(len(matches) <= 1, "Ambiguous candidate drafts")
        release = matches[0] if matches else api(repo, "/releases", "POST", dict(
            target_commitish=build, tag_name=tag, draft=True, prerelease=True, name=tag, body=body,
            make_latest="false"))
    require(release["tag_name"] == tag and release["prerelease"] is True and release["name"] == tag
            and (release["body"] or "").replace("\r\n", "\n") == body, "Conflicting candidate release")
    entry = "/releases/" + str(int(release["id"]))

    def verify(assets):
        seen = set()
        for asset in assets:
            name = asset["name"]
            require(name in files and name not in seen and asset["state"] == "uploaded"
                    and asset["size"] == len(files[name]) and asset["digest"] == "sha256:" + sha(files[name]),
                    "Unexpected remote candidate asset")
            seen.add(name)
        return seen

    existing = verify(release["assets"])
    for name in sorted(files.keys() - existing):
        require(release["draft"] is True, "Refuse to alter an already published candidate")
        verify([api(repo, entry + "/assets?name=" + urllib.parse.quote(name), "POST", files[name])])
    require(verify(api(repo, entry + "/assets")) == files.keys() and tag_commit(api, tag) == build,
            "Candidate upload incomplete or tag changed")
    if release["draft"]:
        release = api(repo, entry, "PATCH", dict(draft=False, prerelease=True, make_latest="false"))
    require(release["draft"] is False and release["prerelease"] is True and release["tag_name"] == tag
            and verify(release["assets"]) == files.keys(), "Incomplete candidate release")
    return sha(files["wheel-result.json"])
