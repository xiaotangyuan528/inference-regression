"""Read-only GitHub downloads. TLS exceptions require a separately trusted manifest."""
import re
import ssl
import sys
from pathlib import Path
from urllib.parse import urlsplit

from host_paths import ENV_FILE

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
from artifact_specs import ARTIFACTS

SWITCH = "UCM_DAILY_INSECURE_DOWNLOADS"
PINS = {kind: spec.pin for kind, spec in ARTIFACTS.items()}


def settings(env, kinds):
    flag = env.get(SWITCH, "0")
    if flag not in ("0", "1"):
        raise ValueError(f"{ENV_FILE} 的 {SWITCH} 只接受 0 或 1")
    if env.get("GIT_SSL_NO_VERIFY") or env.get("HARNESS_ALLOW_INSECURE_TLS") == "1":
        raise ValueError(f"请取消全局 TLS 例外。仅公开取包可在 {ENV_FILE} 设置 {SWITCH}")
    if flag == "0":
        return {}
    if env.get("UCM_AUTO_BUILD", "0") != "0" or env.get("UCM_RC_PUBLISH", "0") != "0":
        raise ValueError("跳过下载证书校验仅支持只读任务。请关闭自动出包和 RC 发布")
    pins = {}
    for kind in sorted(set(kinds)):
        key = PINS[kind]
        value = env.get(key, "")
        if not re.fullmatch("[0-9a-f]{64}", value):
            raise ValueError(f"跳过证书校验需要独立可信的清单摘要。请在 {ENV_FILE} 设置 {key} 或恢复证书校验")
        pins[kind] = value
    return pins


def for_batch(env, kinds):
    """Global policy errors stop the batch. A missing trust pin blocks only its artifact."""
    settings(env, ())
    pins, problems = {}, {}
    for kind in sorted(set(kinds)):
        try:
            pins.update(settings(env, (kind,)))
        except ValueError as exc:
            problems[kind] = str(exc)
    return pins, problems


def public_get(url, *, limit=65536):
    """Read public refs and release manifests without changing any global HTTPS context."""
    from download import fetch
    parsed = urlsplit(url)
    advertisement = (parsed.netloc == "github.com" and parsed.query == "service=git-upload-pack"
                     and re.fullmatch(r"/[\w.-]+/[\w.-]+\.git/info/refs", parsed.path)
                     and ".." not in parsed.path)
    if (parsed.scheme != "https" or parsed.netloc not in ("api.github.com", "github.com")
            or parsed.fragment or (parsed.query and not advertisement)):
        raise ValueError("Unexpected public GitHub URL")
    return fetch(url, limit=limit, options={"context": ssl._create_unverified_context()})


def filter_selection(result, pins, origin=None):
    """Reject a changed manifest before any package is fetched or case is considered ready."""
    for kind, pin in pins.items():
        item = result["candidates"].get(kind)
        if item and item.get("lock") != pin:
            label = origin or f"{ENV_FILE} 的 {PINS[kind]}"
            result["repositories"][kind].update(
                status="incomplete", phase="manifest",
                error=f"清单与 {label} 不符。请从可信通道重新核实或恢复证书校验")
            del result["candidates"][kind]
