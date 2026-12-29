"""Lock the latest verified Nightly for a Beijing day and a single hardware target."""
import hashlib
import os
from pathlib import Path
import re
import ssl
import sys
import tempfile
import time
from datetime import datetime
from functools import lru_cache
from http.client import IncompleteRead, HTTPException
from email.utils import parsedate_to_datetime
from urllib.request import Request, urlopen
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
import download
import nightly_dispatch
import nightly_github
import nightly_contract as contract
from nightly_contract import require

CHANNEL = "UCM_DAILY_WHEEL_CHANNEL"
PAGE_SIZE = 100


class InventoryError(ValueError):
    def __init__(self, message="", snapshot=None):
        super().__init__(message)
        self.snapshot = snapshot


class NotReady(InventoryError):
    """Only absence and an in-progress producer can be retried."""


class MissingNightly(NotReady):
    """The producer and the complete Release inventory both confirmed an empty day."""


def trial_timestamp(env):
    """Get the date from the same HTTPS service that publishes the Wheel. Never set host time."""
    url = "https://api.github.com/rate_limit?trial=" + os.urandom(12).hex()
    try:
        context = ssl.create_default_context(cafile=env.get("UCM_CA_BUNDLE") or None)
        request = Request(url, headers={"Cache-Control": "no-cache"})
        start = time.monotonic()
        with urlopen(request, timeout=12, context=context) as response:
            elapsed = time.monotonic() - start
            require(response.status == 200 and response.url == url and elapsed < 10, "时间响应异常")
            require(response.headers.get("Age", "0") == "0", "时间响应已缓存")
            stamp = parsedate_to_datetime(response.headers["Date"])
            require(stamp.tzinfo is not None, "时间响应缺少时区")
            return stamp.timestamp()
    except (OSError, ValueError, HTTPException, KeyError, TypeError, OverflowError) as exc:
        raise ValueError("无法核对 GitHub 取包日期，请检查 HTTPS 代理和 UCM_CA_BUNDLE，未选用其他日期") from exc


def enabled(env):
    channel = env.get(CHANNEL, "candidate")
    require(channel in ("candidate", "nightly"), f"{CHANNEL} 仅支持 nightly 或 candidate")
    return channel == "nightly"


def check_policy(env, environment):
    contract.target(environment)
    if (env.get("UCM_DAILY_REPLAY_WHEEL") or env.get("UCM_CANDIDATE_MIRROR")
            or env.get(contract.WHEEL.pin) or env.get("GIT_SSL_NO_VERIFY")
            or any(env.get(k, "0") != "0" for k in (
                "UCM_DAILY_INSECURE_DOWNLOADS", "UCM_AUTO_BUILD", "UCM_RC_PUBLISH",
                "HARNESS_ALLOW_INSECURE_TLS"))):
        raise ValueError("Nightly 只读取包需要可信 HTTPS。请取消固定版本、旧摘要、镜像源、"
                         "证书例外和写入选项，或使用 tc02.sh settings --nightly")


def api(path, get):
    root = "https://api.github.com/repos/" + contract.repository()
    return contract.decode(get(root + path, limit=8 * 1024**2))


def pinned(tag, digest):
    """A rollout snapshot may attest the current manifest. It never selects a release."""
    path = contract.CONFIG.with_name("nightly-pins.json")
    return (isinstance(tag, str) and isinstance(digest, str) and bool(re.fullmatch(contract.HEX, digest))
            and path.is_file() and contract.decode(path.read_bytes()).get(tag) == digest)


class PublicReads:
    """Only retry anonymous reads. Metadata must later match a separately trusted manifest."""
    def __init__(self):
        self.verified = True

    def __call__(self, url, **kwargs):
        if self.verified:
            try:
                return download.fetch(url, **kwargs)
            except OSError as exc:
                error = getattr(exc, "reason", exc)
                if (not isinstance(error, ssl.SSLCertVerificationError)
                        or getattr(error, "verify_code", None) not in (18, 19, 20, 21)
                        or os.environ.get("UCM_CA_BUNDLE")):
                    raise
                self.verified = False
                print("公开下载证书不受信任，仅使用与部署包独立摘要一致的当日 Nightly。此轮不可放行。", flush=True)
        repo = contract.repository()
        require(url.startswith((f"https://api.github.com/repos/{repo}/",
                                f"https://github.com/{repo}/releases/download/")), "不是允许的公开下载地址")
        return download.fetch(url, options={"context": ssl._create_unverified_context()}, **kwargs)


def latest(day, get, environment="a2"):
    """Check every page. Release order is unrelated to the integer build sequence."""
    start = contract.prefix(day, environment)
    matches = {}
    for page in range(1, 26):
        releases = api(f"/releases?per_page={PAGE_SIZE}&page={page}", get)
        require(isinstance(releases, list), "公开 Release 列表无效")
        for row in releases:
            require(isinstance(row, dict), "Release 条目无效")
            if row.get("draft") is True:
                continue
            tag = row.get("tag_name")
            require(isinstance(tag, str), "Release 标签无效")
            if not tag.startswith(start):
                continue
            match = re.fullmatch(re.escape(start) + r"(?:-([1-9][0-9]{0,2}))?", tag)
            require(match is not None, "当日标签格式错误")
            number = int(match[1] or 1)
            require(number not in matches and tag == contract.identity(day, number, environment)[0],
                    "当日编号重复或标签不规范")
            matches[number] = row
        if len(releases) < PAGE_SIZE:
            break
    else:
        raise ValueError("Nightly 列表过长，尚未核对全部 Release")
    if not matches:
        return None
    n = max(matches)
    row = matches[n]
    require(row.get("draft") is False and row.get("prerelease") is True, "最新 Nightly 发布类型不匹配")
    return n, row


def check_asset_index(assets, tag, filename):
    names = {contract.WHEEL.manifest, contract.SUMS, filename}
    require(isinstance(assets, dict) and assets.keys() == names,
            "需要同一 Release 的 Wheel、wheel-result.json 和 SHA256SUMS")
    seen = set()
    for name, item in assets.items():
        limit = 128 * 1024**2 if name == filename else 65536
        require(isinstance(item, dict) and type(item.get("id")) is int and item["id"] > 0
                and item["id"] not in seen and type(item.get("size")) is int and 0 < item["size"] <= limit
                and isinstance(item.get("sha256"), str) and re.fullmatch(contract.HEX, item["sha256"]),
                "附件 ID、大小或摘要异常")
        seen.add(item["id"])
        contract.asset_url(item.get("url"), tag, name)


def assets_for(row, filename):
    tag = row["tag_name"]
    assets = {}
    require(type(row.get("id")) is int and row["id"] > 0, "Release ID 无效")
    require(isinstance(row.get("assets"), list), "Release 附件格式无效")
    for entry in row["assets"]:
        require(isinstance(entry, dict) and isinstance(entry.get("name"), str), "Release 附件无效")
        name = entry["name"]
        require(name not in assets and entry.get("state") == "uploaded",
                "Release 附件集合不完整、重复或状态无效")
        require(isinstance(entry.get("digest"), str) and entry["digest"].startswith("sha256:"),
                "附件缺少 SHA-256")
        assets[name] = dict(id=entry.get("id"), url=entry.get("browser_download_url"),
                            size=entry.get("size"), sha256=entry["digest"][7:])
    check_asset_index(assets, tag, filename)
    return assets


def verify_assets(assets, data):
    filename = data["filename"]
    check_asset_index(assets, data["tag"], filename)
    require(assets[filename]["sha256"] == data["sha256"] and
            assets[contract.SUMS]["sha256"] == hashlib.sha256(contract.sums(data)).hexdigest(),
            "Wheel 摘要、清单与 SHA256SUMS 不一致")


def verify_run(row, data, get):
    """Publishing can be retried against the original successful build artifact."""
    sha = data["workflow_sha"]
    require(row["target_commitish"] == sha, "Release 提交不符")
    ref = api("/git/ref/tags/" + data["tag"], get)
    require(ref["ref"] == "refs/tags/" + data["tag"] and ref["object"]["type"] == "commit"
            and ref["object"]["sha"] == sha, "标签与出包提交不一致")
    run = api(f"/actions/runs/{data['run_id']}", get)
    require(type(run["id"]) is int and run["id"] == data["run_id"] and run["head_sha"] == sha
            and run["path"] == data["workflow_file"]
            and run["head_branch"] == contract.policy()["workflow_branch"]
            and run["head_repository"]["full_name"] == run["repository"]["full_name"] == contract.repository()
            and run["event"] in ("schedule", "workflow_dispatch")
            and type(run["run_attempt"]) is int and run["run_attempt"] >= data["run_attempt"],
            "出包工作流、来源仓库、触发事件或构建轮次不匹配")
    require(isinstance(run.get("created_at"), str), "出包任务缺少创建时间")
    when = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
    require(when.tzinfo and contract.business_date(when.timestamp()) == data["business_date"],
            "出包任务创建日与标签不一致")
    if run["status"] in ("queued", "in_progress", "waiting", "pending", "requested"):
        raise NotReady("Nightly 出包工作流尚未结束")
    require(run["status"] == "completed" and run["conclusion"] == "success", "Nightly 出包工作流未通过")
    return dict(event=run["event"], published_attempt=run["run_attempt"])


def publication(day, environment, metadata, directory):
    """Only a complete, empty snapshot permits a request. Never select an older public build."""
    chip = contract.target(environment)["chip"]

    def read(path):
        # Preserve transport failures for the timer's bounded retry policy.
        try:
            return api(path, metadata)
        except (TimeoutError, HTTPException) as exc:
            raise ConnectionError("Nightly 状态查询中断") from exc

    state = nightly_dispatch.inventory(read, chip=chip, day=day, directory=directory)
    require(isinstance(state, dict) and {"latest_build", "latest_published"} <= state.keys(),
            "Nightly 缺少构建或发布状态")
    status = state.get("status")
    build, public = state.get("latest_build"), state.get("latest_published")
    identity = f"{chip} {day}"
    require(state.get("chip") == chip and state.get("business_date") == day,
            "出包状态机型或日期与看护计划不符")
    require(all(row is None or (isinstance(row, dict) and row.get("chip") == chip
                                and row.get("business_date") == day) for row in (build, public)),
            "构建或发布记录与看护计划不一致")
    if state.get("complete") is not True:
        status = "unknown"
    print(f"NIGHTLY_STATUS={status} TARGET={chip} DATE={day} "
          f"RUN={(build or {}).get('run_id', '-')} PUBLISHED={(public or {}).get('version', '-')}", flush=True)
    if status == "unknown":
        raise InventoryError(f"{identity} 出包状态未知，禁止补包和选包。{state.get('reason') or ''}", state)
    if status == "ready":
        require(build is None and public is None and latest(day, metadata, environment) is None,
                "缺包状态与实际构建或发布记录矛盾")
        raise MissingNightly(f"{identity} 暂无公开的 KV Client Nightly，未改用旧版或 RC", state)
    require(build is not None and build.get("status") == ("success" if status == "already_published" else status),
            "出包状态与最新构建记录不一致")
    run = f"{identity} {build.get('phase')} {status} {build.get('url')}"
    if status == "in_progress":
        raise NotReady(f"{run}，等待本次构建结束", state)
    if status in ("failed", "cancelled"):
        last = f"，已发布的 {public.get('version', '-')} 只作诊断" if public else ""
        raise InventoryError(f"{run}，最新构建未通过{last}，请核对出包任务", state)
    require(status == "already_published" and build == public and build.get("phase") == "published",
            "最新构建与已发布版本不匹配")
    selected = latest(day, metadata, environment)
    require(selected is not None, "出包状态与公开 Release 列表矛盾")
    return selected[0], selected[1], public


def verify_publication(proof, data, lock):
    record = proof["publication"]
    expected = {key: data[key] for key in ("chip", "business_date", "version", "tag", "sequence", "source_sha",
                                          "workflow_sha", "run_id", "run_attempt")}
    expected.update(release_id=proof["release_id"], attempt=proof["published_attempt"],
                    published_attempt=proof["published_attempt"], wheel_sha256=data["sha256"],
                    manifest_sha256=lock, status="success", phase="published",
                    url=f"https://github.com/{contract.repository()}/actions/runs/{data['run_id']}")
    require(isinstance(record, dict) and type(record.get("artifact_id")) is int and record["artifact_id"] > 0
            and record.get("evidence_level") in ("legacy", "manifest")
            and all(type(record.get(k)) is type(v) and record.get(k) == v for k, v in expected.items()),
            "Nightly 构建、发布和下载制品的身份或摘要不一致")


def resolve(day, environment, *, get=None, metadata=None, helper_dir=None):
    public = PublicReads() if get is None and metadata is None else None
    get = get or public or download.fetch
    # Share the same responses with the producer and the independent consumer checks.
    # Discard them on every new poll, including after a dispatch.
    metadata = lru_cache(maxsize=None)(metadata or get)
    n, row, record = publication(day, environment, metadata, helper_dir)
    tag, version = contract.identity(day, n, environment)
    directory = contract.base(tag)
    assets = assets_for(row, contract.WHEEL.filename.format(version=version))

    def small(name):
        asset = assets[name]
        raw = get(asset["url"], limit=asset["size"])
        require(len(raw) == asset["size"] and hashlib.sha256(raw).hexdigest() == asset["sha256"],
                name + " 内容与 Release 不匹配")
        return raw

    raw = small(contract.WHEEL.manifest)
    data = contract.validate(contract.decode(raw), directory, environment)
    verify_assets(assets, data)
    require(small(contract.SUMS) == contract.sums(data), "校验文件内容不匹配")
    proof = verify_run(row, data, metadata)
    lock = assets[contract.WHEEL.manifest]["sha256"]
    if public and not public.verified:
        require(pinned(tag, lock), "最新 Nightly 缺少匹配的独立摘要，请配置可信 CA 或更新部署包。不会退回旧版")
    candidate = {k: data[k] for k in ("source_sha", "version", "filename", "sha256")}
    candidate.update(base=directory, lock=lock,
                     nightly=dict(release_id=row["id"], environment=environment, assets=assets,
                                  tag=tag, business_date=day, sequence=n, run_id=data["run_id"],
                                  run_attempt=data["run_attempt"], workflow_sha=data["workflow_sha"],
                                  publication=record, **proof))
    verify_publication(candidate["nightly"], data, lock)
    print(f"NIGHTLY={tag} VERSION={version} SOURCE={data['source_sha']} "
          f"RELEASE_ID={row['id']} BUILD_RUN={data['run_id']} SHA256={data['sha256']} "
          f"EVIDENCE={record['evidence_level']}", flush=True)
    result = dict(source=data["source_sha"], candidates={"wheel": candidate},
                  repositories={"wheel": dict(status="ready", phase="nightly", version=version)})
    if public and not public.verified:
        result["downloadTlsVerified"] = False
    return result


def select(started, environment, *, wait=0, interval=300, env=None, dispatch_receipt=None,
           on_wait=None, cancel=None, deadline=None):
    day = contract.business_date(started)
    if deadline is None:
        deadline = time.monotonic() + wait

    def pause(seconds):
        if on_wait:
            on_wait()
        if cancel is None:
            time.sleep(seconds)
        elif cancel.wait(seconds):
            raise ValueError("批次取消，停止等包")

    reader = None
    chip = contract.target(environment)["chip"]
    directory = Path(env[nightly_github.TOKEN_FILE]).parent if env and env.get(nightly_github.TOKEN_FILE) else None
    if dispatch_receipt is not None:
        require(chip in ("A2", "A5") and wait > 0 and env and env.get(nightly_github.DISPATCH) == "1"
                and env.get("UCM_DAILY_DRILL") != "1", "补包只适用于明确启用的 A2/A5 Nightly 定时任务")
        token = nightly_github.service_token(env)
        require(token, "自动补包需要站点 GitHub 令牌，请使用 tc02.sh github-dispatch 配置")
    if env is not None:
        identity = "configured" if env.get(nightly_github.TOKEN_FILE) else "anonymous"
        print(f"NIGHTLY_QUERY={day} TARGET={environment} AUTH={identity} "
              f"WAIT_SECONDS={wait} POLL_SECONDS={interval}", flush=True)
    while True:
        try:
            if reader is None and env is not None:
                if dispatch_receipt is None:
                    reader = nightly_github.service_reader(env, contract.repository())
                else:
                    reader = nightly_github.metadata_reader(env[nightly_github.USER], contract.repository(), token=token)
            if reader is None:
                require(dispatch_receipt is None, "自动补包需要已认证的状态查询")
                return resolve(day, environment)
            try:
                return resolve(day, environment, metadata=reader, helper_dir=directory)
            except MissingNightly:
                if dispatch_receipt is not None and time.monotonic() < deadline:
                    status = nightly_dispatch.request(directory, token, day, dispatch_receipt, chip=chip,
                                                      deadline=deadline, cancel=cancel)
                    dispatch_receipt = None
                    if status == "already_published":
                        continue
                raise
            except NotReady:
                # Once a build was observed, a later empty poll cannot authorize a dispatch.
                dispatch_receipt = None
                raise
        except NotReady as exc:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if wait:
                    raise NotReady(f"{exc}，等包窗口 {wait} 秒已结束，未启动用例", exc.snapshot) from None
                raise
            seconds = min(interval, remaining)
            print(f"{exc}，{seconds:.0f} 秒后再查，剩余窗口 {remaining:.0f} 秒。", flush=True)
            pause(seconds)
        except (OSError, IncompleteRead) as exc:
            if env is None:
                raise
            http = isinstance(exc, HTTPError)
            if http:
                nightly_github.log_quota(exc)
            seconds = nightly_github.retry_seconds(exc) if http else None
            remaining = deadline - time.monotonic()
            if seconds is not None:
                if seconds > remaining:
                    raise ValueError(f"GitHub API 限流，当前等待时间不足。请至少 {seconds} 秒后重试") from None
                reason = "GitHub API 限流"
            elif http and exc.code in (403, 429) and (exc.headers or {}).get("X-RateLimit-Remaining") == "0":
                raise ValueError("GitHub API 额度已用完，无法确定恢复时间。请稍后重试") from None
            elif remaining > 0 and download.transient(exc):
                # The short per-request retries are exhausted. Only the timer has a wait budget.
                # Never replay rejected access, failed TLS checks or invalid release evidence.
                if http and (exc.headers or {}).get("Retry-After"):
                    raise
                seconds = min(interval, remaining)
                reason = f"GitHub HTTP {exc.code}" if http else "GitHub 连接暂时中断"
            else:
                raise
            print(f"{reason}，{seconds:.0f} 秒后重试 {day} 的 Nightly，Wheel 用例尚未启动。", flush=True)
            pause(seconds)


def verify_candidate(item, data):
    proof = item["nightly"]
    contract.validate(data, item["base"], proof["environment"])
    verify_assets(proof["assets"], data)
    require(all(type(proof.get(k)) is int and proof[k] > 0 for k in (
                "release_id", "sequence", "run_id", "run_attempt", "published_attempt"))
            and all(proof[k] == data[k] for k in ("tag", "business_date", "sequence", "run_id",
                                              "run_attempt", "workflow_sha"))
            and all(item[k] == data[k] for k in ("source_sha", "filename", "sha256", "version"))
            and proof["assets"][contract.WHEEL.manifest]["sha256"] == item["lock"]
            and proof["event"] in ("schedule", "workflow_dispatch")
            and proof["published_attempt"] >= data["run_attempt"],
            "归档记录与锁定的 Nightly 不匹配")
    if "publication" in proof:  # Historical reports predate the Actions inventory.
        verify_publication(proof, data, item["lock"])


def stage(item, output, source):
    """Recheck the frozen URLs and digests. Never re-select after a batch starts."""
    proof = item["nightly"]
    tag, version = contract.identity(proof["business_date"], proof["sequence"], proof["environment"])
    filename = contract.WHEEL.filename.format(version=version)
    require(item["base"] == contract.base(tag) and proof["tag"] == tag
            and item["version"] == version and item["filename"] == filename and item["source_sha"] == source,
            "锁定的包名、源码或标签异常")
    assets = proof["assets"]
    check_asset_index(assets, tag, filename)
    public = PublicReads()
    output.mkdir()
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        staged = Path(tmp)
        for name in (contract.WHEEL.manifest, contract.SUMS):
            entry = assets[name]
            raw = public(entry["url"], limit=entry["size"])
            require(len(raw) == entry["size"] and hashlib.sha256(raw).hexdigest() == entry["sha256"],
                    "选包后附件发生变化")
            (staged / name).write_bytes(raw)
        data = contract.decode((staged / contract.WHEEL.manifest).read_bytes())
        verify_candidate(item, data)
        entry = assets[filename]
        wheel = staged / filename
        digest = public(entry["url"], target=wheel, max_bytes=entry["size"])
        if not public.verified:
            require(pinned(tag, item["lock"]), "证书例外只允许取本次部署独立核对过的包")
        require(wheel.stat().st_size == entry["size"] and digest == item["sha256"], "Wheel 摘要或大小不符")
        download.download(item["base"], output, expected_source=source, lock=item["lock"],
                          staged=staged, allow_flat=True)
    return public.verified


def verify_public(environment="a2", *, github_user=None):
    """No systemd, GPU, Docker, installation or posting. Exercise the production downloader."""
    import releases
    if os.getenv("UCM_CA_BUNDLE"):
        os.environ["SSL_CERT_FILE"] = os.environ["UCM_CA_BUNDLE"]
    if github_user is None and (os.getenv(nightly_github.USER) or os.getenv(nightly_github.TOKEN_FILE)):
        check_policy(os.environ, environment)
        result = select(time.time(), environment, env=os.environ)
    elif github_user is None:
        result = select(time.time(), environment)
    else:
        day = contract.business_date(time.time())
        reader = nightly_github.metadata_reader(github_user, contract.repository())
        result = resolve(day, environment, metadata=reader)
    with tempfile.TemporaryDirectory() as tmp:
        releases.stage("wheel", result["candidates"]["wheel"], Path(tmp) / "wheel", result["source"], "")
    print("NIGHTLY_DOWNLOAD=verified 仅完成取包和静态核对，未启动推理。")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--github-user")
    parser.add_argument("--environment", default="a2")
    args = parser.parse_args()
    try:
        verify_public(args.environment, github_user=args.github_user)
    except HTTPError as exc:
        limited = exc.code in (403, 429) and (exc.headers or {}).get("X-RateLimit-Remaining") == "0"
        if limited and not args.github_user and not os.getenv(nightly_github.TOKEN_FILE):
            print("NIGHTLY_DOWNLOAD=incomplete GitHub 匿名 API 配额已用完。可稍后重试，"
                  "或在已有 Git 登录的工作站使用 --verify-nightly --github-user 登录名。", file=sys.stderr)
        else:
            print(f"NIGHTLY_DOWNLOAD=incomplete HTTP {exc.code}", file=sys.stderr)
        sys.exit(2)
    except (ValueError, KeyError, OSError, TypeError, RuntimeError) as exc:
        print(f"NIGHTLY_DOWNLOAD=incomplete {exc}", file=sys.stderr)
        sys.exit(2)
