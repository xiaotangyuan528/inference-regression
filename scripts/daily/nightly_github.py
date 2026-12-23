"""Optional local operator login for metadata only. No service or artifact credentials."""
import json
import os
import re
import subprocess
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

import download


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _credential(login, repository):
    # Git helpers use a line-oriented protocol. Never accept fields from a URL or a release.
    if not (re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", login)
            and re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-][A-Za-z0-9_.-]*", repository)):
        raise ValueError("无效的 GitHub 登录名或仓库名")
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


def metadata_reader(login, repository):
    token = _credential(login, repository)
    opener = build_opener(_NoRedirect())
    base = "https://api.github.com/repos/" + repository

    def request(url, *, timeout):
        req = Request(url, headers={"Accept": "application/vnd.github+json"}, method="GET")
        req.add_unredirected_header("Authorization", "Bearer " + token)
        return opener.open(req, timeout=timeout)

    def read(url, *, limit):
        try:
            return download.fetch(url, limit=limit, opener=request)
        except HTTPError as exc:
            if exc.code == 401:
                raise ValueError("GitHub 登录已失效，请更新本机 Git 凭据") from None
            raise

    account = json.loads(read("https://api.github.com/user", limit=65536))
    if not isinstance(account, dict) or str(account.get("login") or "").lower() != login.lower():
        raise ValueError("Git 凭据与指定 GitHub 账号不一致，已停止验包")

    def get(url, *, limit):
        if not url.startswith(base + "/") or not re.fullmatch(
                r"/(?:releases\?per_page=100&page=[0-9]+|git/ref/tags/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+|actions/runs/[0-9]+)",
                url[len(base):]):
            raise ValueError("登录查询仅允许访问指定仓库的版本列表、标签和运行记录")
        return read(url, limit=limit)

    return get
