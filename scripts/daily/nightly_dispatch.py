"""Optional host-only bridge to the producer's A5 dispatch_nightly.py."""
from email.utils import parsedate_to_datetime
import hashlib
from http.client import IncompleteRead
import json
from pathlib import Path
import tempfile
from types import ModuleType
from urllib.error import HTTPError
from urllib.request import Request, build_opener

import download
import nightly_contract as contract
import nightly_github as github

REVISION = "1dc3d5763b3322e43687be36c51406c9931fba5a"
DIGEST = "8ed1a50baf831088f7fa7b6749dea8a18e722fb63bc6ebf1ad7edf6cb1571fa7"
NAME = f"dispatch_nightly-{REVISION[:12]}.py"


def producer(source):
    # Execute only the bytes we checked. No import from a writable cache or moving branch.
    if hashlib.sha256(source).hexdigest() != DIGEST:
        raise ValueError("出包脚本摘要不符，请重新配置 github-dispatch")
    module = ModuleType("kvclient_producer")
    exec(compile(source, NAME, "exec"), module.__dict__)
    if module.REPO != contract.repository():
        raise ValueError("出包脚本仓库与 Nightly 来源不一致")
    return module


def invoke(module, token, *, day=None):
    """Reuse the producer's checks and deduplication. Preserve GET rate headers for the timer."""
    opener = build_opener(github._NoRedirect())
    sent = False
    server_day = None

    def api(path, payload=None, optional=False):
        nonlocal sent, server_day
        if payload is not None:
            expected = {"ref": "develop", "inputs": {"target": "nightly", "chip": "A5", "daily_date": day}}
            if (not day or sent or day != server_day or payload != expected
                    or path != "/actions/workflows/kvclient-wheel.yml/dispatches"):
                raise module.CheckError("Unexpected dispatch target or Beijing date")
            sent = True
        req = Request(module.API + path, data=json.dumps(payload).encode() if payload is not None else None,
                      headers={"Accept": "application/vnd.github+json", "Content-Type": "application/json",
                               "X-GitHub-Api-Version": "2026-03-10"})
        req.add_unredirected_header("Authorization", "Bearer " + token)
        try:
            with opener.open(req, timeout=30) as reply:
                if day and not sent:
                    date = parsedate_to_datetime(reply.headers.get("Date", ""))
                    server_day = contract.business_date(date.timestamp()) if date.tzinfo else None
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
        return module.dispatch(api, run=day is not None)
    except module.CheckError as exc:
        if sent:
            # The POST may already have reached GitHub. Never repeat it on a lost response.
            return {"status": "unconfirmed"}
        raise ValueError(f"补包前检查未通过，未发起构建。{exc}") from None
    except HTTPError as exc:
        if exc.code in (403, 404) and github.retry_seconds(exc) is None:
            raise ValueError("无法读取出包仓，请检查 Contents、Variables 读取和 Actions 读写权限") from None
        raise


def configure(directory, token):
    """Fetch the standalone producer script once. Enrollment only performs GETs."""
    url = f"https://raw.githubusercontent.com/{contract.repository()}/{REVISION}/.github/kvclient/dispatch_nightly.py"
    source = download.fetch(url)
    result = invoke(producer(source), token)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        path = Path(tmp) / NAME
        path.write_bytes(source)
        path.chmod(0o600)
        path.replace(directory / NAME)
    print(f"NIGHTLY_DISPATCH_CHECK={result['status']} 只读检查，未触发构建。")


def request(directory, token, day, receipt):
    result = invoke(producer((directory / NAME).read_bytes()), token, day=day)
    status = result["status"]
    receipt.write_text(json.dumps(dict(result, requested_day=day, dispatcher=REVISION), indent=2) + "\n",
                       encoding="utf8")
    print(f"NIGHTLY_DISPATCH={status} DATE={day} RUN={result.get('run_id', '-')} RECEIPT={receipt}", flush=True)
    if status == "unconfirmed":
        print("未确认补包回执，请核对 Actions 写权限和运行记录。本批只等包，不重复提交。", flush=True)
    return status
