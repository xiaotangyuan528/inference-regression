"""Pinned, host-only Nightly inventory and optional timed dispatch for both chips."""
from datetime import datetime
from email.utils import parsedate_to_datetime
from functools import lru_cache
import hashlib
from http.client import IncompleteRead
import json
from pathlib import Path
import tempfile
import time
from types import ModuleType
from urllib.error import HTTPError
from urllib.request import Request, build_opener

import download
import nightly_contract as contract
import nightly_github as github

REVISION = "5c4d91000f3597267ccf687d24be6ec47127cc6a"
DIGEST = "d735183e8879824f31960ee5dc6b2bbbb258c2903ca08a67e80c1fd775daeb29"
NAME = f"dispatch_nightly-{REVISION[:12]}.py"


def producer(source):
    # Execute only the bytes we checked. No import from a writable cache or moving branch.
    if hashlib.sha256(source).hexdigest() != DIGEST:
        raise ValueError("出包脚本摘要不符，请重新配置 github-dispatch")
    module = ModuleType("kvclient_producer")
    exec(compile(source, NAME, "exec"), module.__dict__)
    if module.REPO != contract.repository() or module.API != "https://api.github.com/repos/" + module.REPO:
        raise ValueError("出包脚本仓库与 Nightly 来源不一致")
    return module


@lru_cache(maxsize=1)
def remote_source():
    # Anonymous, immutable URL. Do not send a site token to raw.githubusercontent.com.
    url = f"https://raw.githubusercontent.com/{contract.repository()}/{REVISION}/.github/kvclient/dispatch_nightly.py"
    return download.fetch(url)


def load(directory):
    local = directory / NAME if directory else None
    return producer(local.read_bytes() if local and local.is_file() else remote_source())


def inventory(api, *, chip, day, directory=None):
    # The status reader accepts only a GET callback, including at write-enabled sites.
    return load(directory).nightly_status(api, chip=chip, day=day)


def invoke(module, token, *, chip, day=None, before_post=None):
    """Reuse the producer's checks and deduplication. Preserve GET rate headers for the timer."""
    opener = build_opener(github._NoRedirect())
    sent = False
    server_time = None
    if chip not in ("A2", "A5"):
        raise ValueError("补包只支持 A2 和 A5")

    def now():
        if server_time is None:
            raise module.CheckError("No trusted GitHub date")
        stamp, checked = server_time
        return datetime.fromtimestamp(stamp + (time.monotonic() - checked), contract.CHINA)

    # An invocation owns its module. A skewed host clock must not select a different day.
    module.now = now

    def api(path, payload=None, optional=False):
        nonlocal sent, server_time
        if payload is not None:
            expected = {"ref": "develop", "inputs": {"target": "nightly", "chip": chip, "daily_date": day}}
            if (not day or sent or before_post is None or day != now().strftime("%Y%m%d") or payload != expected
                    or path != "/actions/workflows/kvclient-wheel.yml/dispatches"):
                raise module.CheckError("Unexpected dispatch target or Beijing date")
            before_post()
            sent = True
        req = Request(module.API + path, data=json.dumps(payload).encode() if payload is not None else None,
                      headers={"Accept": "application/vnd.github+json", "Content-Type": "application/json",
                               "Cache-Control": "no-cache",
                               "X-GitHub-Api-Version": "2026-03-10"})
        req.add_unredirected_header("Authorization", "Bearer " + token)
        try:
            with opener.open(req, timeout=30) as reply:
                if not sent:
                    try:
                        date = parsedate_to_datetime(reply.headers.get("Date", ""))
                    except (ValueError, TypeError, OverflowError):
                        raise module.CheckError("Missing or malformed GitHub date") from None
                    if not date.tzinfo or reply.headers.get("Age", "0") != "0":
                        raise module.CheckError("Invalid or cached GitHub date")
                    server_time = date.timestamp(), time.monotonic()
                return json.load(reply)
        except HTTPError as exc:
            if sent:
                github.log_quota(exc)
                print(f"NIGHTLY_DISPATCH_HTTP={exc.code}", flush=True)
            if optional and exc.code == 404 and payload is None:
                exc.close()
                return {}
            raise
        except IncompleteRead:
            if sent:
                raise module.CheckError("Incomplete dispatch receipt") from None
            raise

    try:
        return module.dispatch(api, run=day is not None, chip=chip, day=day)
    except module.CheckError as exc:
        if sent:
            # The POST may already have reached GitHub. Never repeat it on a lost response.
            return {"status": "unconfirmed"}
        raise ValueError(f"补包前检查未通过，未发起构建。{exc}") from None
    except HTTPError as exc:
        if exc.code in (403, 404) and github.retry_seconds(exc) is None:
            raise ValueError("无法读取出包仓，请检查 Contents、Variables 读取和 Actions 读写权限") from None
        raise


def configure(directory, token, *, chip):
    """Fetch the standalone producer script once. Enrollment only performs GETs."""
    source = remote_source()
    result = invoke(producer(source), token, chip=chip)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        path = Path(tmp) / NAME
        path.write_bytes(source)
        path.chmod(0o600)
        path.replace(directory / NAME)
    print(f"NIGHTLY_DISPATCH_CHECK={result['status']} 只读检查，未触发构建。")


def request(directory, token, day, receipt, *, chip, deadline, cancel=None):
    """Persist an uncertain receipt before a non-idempotent write, even if the host stops."""
    identity = dict(chip=chip, requested_day=day, dispatcher=REVISION)

    def reserve():
        if time.monotonic() >= deadline or (cancel is not None and cancel.is_set()):
            raise ValueError("已取消或等包窗口已结束，未发起构建")
        with receipt.open("x", encoding="utf8") as stream:
            json.dump(dict(identity, status="unconfirmed"), stream)

    if receipt.exists():
        return "unconfirmed"
    result = invoke(load(directory), token, chip=chip, day=day, before_post=reserve)
    status = result["status"]
    with tempfile.TemporaryDirectory(dir=receipt.parent) as tmp:
        path = Path(tmp) / receipt.name
        path.write_text(json.dumps({**identity, **result}, indent=2) + "\n", encoding="utf8")
        path.replace(receipt)
    print(f"NIGHTLY_DISPATCH={status} TARGET={chip} DATE={day} RUN={result.get('run_id', '-')} RECEIPT={receipt}",
          flush=True)
    if status not in ("dispatched", "unconfirmed", "in_progress", "already_published"):
        raise ValueError(f"{chip} {day} 补包复查 {status}，未提交构建。{result.get('url', '')}")
    if status == "unconfirmed":
        print("未确认补包回执，请核对 Actions 写权限和运行记录。本批只等包，不重复提交。", flush=True)
    return status
