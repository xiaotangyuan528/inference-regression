"""Anonymous GitHub ref discovery. Only exhausted REST quotas use Git smart HTTP."""
import json
import re
import sys
from urllib.error import HTTPError

LIMIT = 8 * 1024 * 1024
SERVICE = b"001e# service=git-upload-pack\n0000"


def advertised(data):
    """Parse a complete v0 upload-pack advertisement, without executing a Git client."""
    if not data.startswith(SERVICE) or len(data) > LIMIT:
        raise ValueError("Invalid Git ref advertisement")
    pos = len(SERVICE)
    refs = {}
    while True:
        header = data[pos:pos+4]
        if not re.fullmatch(rb"[0-9a-fA-F]{4}", header):
            raise ValueError("Invalid Git ref packet header")
        length = int(header, 16)
        if length == 0:
            if pos + 4 != len(data) or not refs:
                raise ValueError("Invalid Git ref terminator")
            return refs
        packet = data[pos+4:pos+length]
        if not 46 <= length <= 65520 or pos + length > len(data):
            raise ValueError("Incomplete Git ref packet")
        pos += length
        if not refs:
            packet = packet.partition(b"\0")[0]  # HEAD capabilities
        sha, space, name = packet.removesuffix(b"\n").partition(b" ")
        if (not space or not re.fullmatch(rb"[0-9a-f]{40}", sha)
                or not name or re.search(rb"[\x00-\x20\x7f]", name) or name in refs):
            raise ValueError("Invalid or duplicate Git reference")
        refs[name] = sha.decode("ascii")


def lookup(repo, endpoint, get):
    url = f"https://api.github.com/repos/{repo}/git/{endpoint}"
    try:
        return json.loads(get(url, limit=LIMIT))
    except HTTPError as exc:
        if (exc.code not in (403, 429) or not exc.headers
                or exc.headers.get("X-RateLimit-Remaining") != "0"):
            raise
    print("GitHub REST 额度已用完，使用公开 HTTPS 读取同一仓库的 Git 引用。", file=sys.stderr)
    refs = advertised(get(f"https://github.com/{repo}.git/info/refs?service=git-upload-pack",
                          limit=LIMIT))
    if endpoint.startswith("ref/heads/"):
        name = "refs/" + endpoint[4:]
        if name.encode() not in refs:
            raise ValueError("Missing requested upstream branch")
        return dict(ref=name, object=dict(type="commit", sha=refs[name.encode()]))
    if endpoint.startswith("matching-refs/tags/"):
        prefix = ("refs/" + endpoint[len("matching-refs/"):]).encode()
        return [{"ref": name.decode("utf-8")} for name in refs
                if name.startswith(prefix) and not name.endswith(b"^{}")]
    raise ValueError("Unsupported Git reference query")
