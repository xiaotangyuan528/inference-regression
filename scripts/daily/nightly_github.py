"""Read GitHub metadata. Keep site tokens and workstation Git logins separate."""
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

import download

USER = "UCM_DAILY_GITHUB_USER"
TOKEN_FILE = "UCM_DAILY_GITHUB_TOKEN_FILE"
DISPATCH = "UCM_DAILY_NIGHTLY_DISPATCH"


def log_quota(error):
    """Keep the evidence for an API rejection without URLs, tokens or response bodies."""
    if error.code not in (403, 429) or not (error.url or "").startswith("https://api.github.com/"):
        return
    headers = error.headers or {}
    fields = []
    for name in ("Limit", "Used", "Remaining", "Reset"):
        number = headers.get("X-RateLimit-" + name, "")
        if re.fullmatch("[0-9]{1,12}", number):
            fields.append(f"{name.upper()}={number}")
    print(f"NIGHTLY_API_HTTP={error.code}", *fields, flush=True)


def retry_seconds(error):
    """Use GitHub's clock, since the site's wall clock can be hours ahead."""
    headers = error.headers or {}
    if error.code not in (403, 429) or not (error.url or "").startswith("https://api.github.com/"):
        return None
    wait = headers.get("Retry-After", "")
    delays = [int(wait)] if re.fullmatch(r"[0-9]{1,10}", wait) else []
    if headers.get("X-RateLimit-Remaining") == "0":
        try:
            server = parsedate_to_datetime(headers["Date"])
            if server.tzinfo is not None:
                delays.append(int(headers["X-RateLimit-Reset"]) - int(server.timestamp()) + 1)
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            pass
    if not delays and error.code == 429:
        return 60
    return max(60, *delays) if delays else None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _validate(login, repository):
    if not (re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", login)
            and re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-][A-Za-z0-9_.-]*", repository)):
        raise ValueError("无效的 GitHub 登录名或仓库名")


def _credential(login, repository):
    # Git helpers use a line-oriented protocol. Never accept fields from a URL or a release.
    _validate(login, repository)
    query = f"protocol=https\nhost=github.com\npath={repository}.git\nusername={login}\n\n"
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("UCM_", "GH_", "GITHUB_", "GIT_", "GCM_TRACE"))}
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    try:
        result = subprocess.run(["git", "-c", "credential.interactive=false", "credential", "fill"],
                                input=query.encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("无法读取本机 GitHub 登录，请检查 Git 凭据管理器中的账号") from None
    token = next((line[9:] for line in result.stdout.splitlines() if line.startswith(b"password=")), b"")
    if not re.fullmatch(rb"[!-~]+", token):
        raise ValueError("本机 GitHub 登录凭据无效")
    return token.decode("ascii")


def service_token(env):
    """Only the host may read the dedicated token. Never borrow a publisher's credential."""
    login, filename = env.get(USER, ""), env.get(TOKEN_FILE, "")
    if not login and not filename:
        return None
    if not login or not filename:
        raise ValueError(f"Nightly 账号配置不完整，请同时配置 {USER} 和 {TOKEN_FILE}")
    path = Path(filename)
    if not path.is_absolute() or path.resolve() != path or any(
            env.get(k) and Path(env[k]).resolve() == path for k in ("UCM_BUILD_TOKEN_FILE", "UCM_RC_TOKEN_FILE")):
        raise ValueError(f"{TOKEN_FILE} 必须指向单独的站点令牌文件，请勿复用出包或发布凭据")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(fd)
            private = os.name != "posix" or (info.st_uid == os.geteuid()
                                             and stat.S_IMODE(info.st_mode) in (0o400, 0o600))
            if not private or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 4096:
                raise ValueError(f"请检查 {TOKEN_FILE} 的属主、文件类型和权限 0600 或 0400")
            raw = source.read(4097).rstrip(b"\r\n")
    except OSError:
        raise ValueError(f"无法读取 {TOKEN_FILE}，请检查宿主机上的令牌文件") from None
    if not re.fullmatch(rb"[!-~]{1,4096}", raw):
        raise ValueError(f"{TOKEN_FILE} 内容无效，请使用单行令牌")
    return raw.decode("ascii")


def service_reader(env, repository):
    token = service_token(env)
    if token is not None:
        return metadata_reader(env[USER], repository, token=token)


def metadata_reader(login, repository, *, token=None):
    _validate(login, repository)
    site = token is not None
    if site:
        if not re.fullmatch(r"[!-~]{1,4096}", token):
            raise ValueError("站点令牌格式无效")
    else:
        token = _credential(login, repository)
    opener = build_opener(_NoRedirect())
    base = "https://api.github.com/repos/" + repository
    identity = "https://api.github.com/user"
    quota = {}

    def request(url, *, timeout):
        req = Request(url, headers={"Accept": "application/vnd.github+json"}, method="GET")
        req.add_unredirected_header("Authorization", "Bearer " + token)
        response = opener.open(req, timeout=timeout)
        if site and url == identity:
            for name in ("Limit", "Remaining"):
                value = getattr(response, "headers", {}).get("X-RateLimit-" + name, "")
                if re.fullmatch("[0-9]{1,9}", value):
                    quota[name] = value
        return response

    def read(url, *, limit):
        try:
            return download.fetch(url, limit=limit, opener=request)
        except HTTPError as exc:
            if exc.code == 401:
                if site:
                    raise ValueError("Nightly 令牌失效，请用 tc02.sh github-read 或 github-dispatch 重新配置") from None
                raise ValueError("GitHub 登录已失效，请更新本机 Git 凭据") from None
            headers = exc.headers or {}
            if (site and exc.code == 403 and headers.get("X-RateLimit-Remaining") != "0"
                    and not headers.get("Retry-After")):
                log_quota(exc)
                raise ValueError("GitHub 拒绝读取，请核对出包仓的 Contents 和 Actions 只读权限") from None
            raise

    account = json.loads(read(identity, limit=65536))
    if not isinstance(account, dict) or str(account.get("login") or "").lower() != login.lower():
        if site:
            raise ValueError("令牌与站点 GitHub 账号不一致，已停止取包")
        raise ValueError("Git 凭据与指定 GitHub 账号不一致，已停止验包")
    if site:
        print("NIGHTLY_API=authenticated"
              f" LIMIT={quota.get('Limit', '?')} REMAINING={quota.get('Remaining', '?')}", flush=True)

    def get(url, *, limit):
        if not url.startswith(base + "/") or not re.fullmatch(
                r"/(?:releases\?per_page=100&page=[1-9][0-9]*|git/ref/tags/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+"
                r"|actions/runs/[1-9][0-9]*(?:/(?:artifacts|attempts/[1-9][0-9]*/jobs)\?per_page=100&page=[1-9][0-9]*)?"
                r"|actions/workflows/kvclient-wheel\.yml/runs\?branch=develop&created="
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}T16%3A00%3A00Z\.\.[0-9]{4}-[0-9]{2}-[0-9]{2}T15%3A59%3A59Z"
                r"&per_page=100&page=[1-9][0-9]*)",
                url[len(base):]):
            raise ValueError("登录查询仅允许访问指定仓库的版本列表、标签和运行记录")
        return read(url, limit=limit)

    return get
