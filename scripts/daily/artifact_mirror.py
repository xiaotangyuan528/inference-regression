"""Read-only, site-managed HTTPS index. Never follows a redirect or dispatches a build."""
import hashlib
from http.client import HTTPException
import json
import re
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler

from artifact_sources import candidate_tag
from download import fetch, validate

KEY = "UCM_CANDIDATE_MIRROR"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def configured(env):
    value = env.get(KEY, "")
    if not value:
        return ""
    bad = ValueError(f"请在 daily.env 设置 {KEY} 为不含凭据、查询串或片段的 HTTPS 地址")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise bad from None
    if (parsed.scheme != "https" or not parsed.hostname or port == 0 or parsed.username is not None
            or not re.fullmatch(r"https://[A-Za-z0-9.:\[\]_-]+(?:/[A-Za-z0-9._~-]+)*/?", value)
            or set(parsed.path.split("/")) & {".", ".."}):
        raise bad
    if any(env.get(switch, "0") != "0" for switch in
           ("UCM_AUTO_BUILD", "UCM_RC_PUBLISH", "UCM_DAILY_INSECURE_DOWNLOADS")):
        raise ValueError("镜像站仅支持可信 HTTPS 只读下载，请关闭自动出包、RC 发布和临时 TLS 例外")
    return value.rstrip("/")


def read(url, *, options=None, **kwargs):
    if options or urlsplit(url).scheme != "https":
        raise ValueError("镜像站必须使用可信 HTTPS")
    return fetch(url, opener=build_opener(NoRedirect()).open, **kwargs)


def base(root, kind, version):
    if kind not in ("wheel", "mooncake") or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}rc[0-9]+", version):
        raise ValueError("Invalid mirror artifact or version")
    return root + "/" + candidate_tag(kind, version)


def resolve(root, kinds, interface, selection, version=""):
    """Read the index only once. Each artifact has an independent manifest and error."""
    source, rows = "", {}
    if version:
        if len(kinds) != 1:
            raise ValueError("指定版本需要选择同一制品类型")
    else:
        catalog = json.loads(read(root + "/latest.json"))
        source, rows = catalog["source_sha"], catalog["artifacts"]
        if not isinstance(rows, dict) or not re.fullmatch("[a-f0-9]{40}", source):
            raise ValueError("Invalid mirror latest.json")
    candidates, repositories = {}, {}
    for kind in sorted(kinds):
        try:
            requested = version or rows[kind]["version"]
            location = base(root, kind, requested)
            raw = read(location + "/" + kind + "-result.json")
            lock = hashlib.sha256(raw).hexdigest()
            if not version and rows[kind]["manifest_sha256"] != lock:
                raise ValueError("Mirror manifest digest mismatch")
            data = validate(raw, location, kind == "mooncake", source, interface)
            candidates[kind] = selection(data, location, lock)
            repositories[kind] = dict(status="ready", phase="mirror", version=requested)
            source = data["source_sha"]
        except (OSError, KeyError, TypeError, ValueError, HTTPException) as exc:
            repositories[kind] = dict(status="incomplete", phase="mirror",
                                      error=f"镜像站 {kind} 清单或来源检查失败 ({type(exc).__name__})")
    return dict(source=source, candidates=candidates, repositories=repositories)
