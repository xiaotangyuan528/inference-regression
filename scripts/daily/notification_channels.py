"""Host-only channel selection. A local outbox never asserts remote delivery."""
if __package__:
    from . import workspace
else:
    import workspace

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT = "xiaoluban"
SWITCH = "UCM_NOTIFY_CHANNEL"
POLICY = "UCM_NOTIFY_WHEN"
XIAOLUBAN = "http://xiaoluban.rnd.huawei.com:80/"


@dataclass(frozen=True)
class Credential:
    key: str
    label: str
    secret: bool = True


@dataclass(frozen=True)
class Channel:
    script: str
    credentials: tuple
    endpoint: str = ""
    label: str = ""
    delivered: str = "confirmed"

    @property
    def required(self):
        return tuple(field.key for field in self.credentials)

    def collect(self, prompt, hidden):
        return {field.key: (hidden if field.secret else prompt)(self.label + field.label + "  ").strip()
                for field in self.credentials}


CHANNELS = {
    "xiaoluban": Channel("xiaoluban.py", (Credential("UCM_XIAOLUBAN_RECEIVER", "接收人工号", secret=False),
                                          Credential("UCM_XIAOLUBAN_TOKEN", "发送 Token")),
                         XIAOLUBAN, "小鲁班"),
    "outbox": Channel("outbox.py", (), label="本地归档", delivered="recorded"),
}
HOST_ONLY = frozenset({SWITCH, *(key for entry in CHANNELS.values() for key in entry.required)})


def name(env):
    if env.get(POLICY) == "off":
        return "disabled"
    key = env.get(SWITCH, DEFAULT)
    return key if key in CHANNELS else "invalid"


def channel(env):
    key = name(env)
    if key not in CHANNELS:
        raise ValueError("请检查 UCM_NOTIFY_CHANNEL 和 UCM_NOTIFY_WHEN")
    return CHANNELS[key]


def issues(env, file, credentials=True):
    if env.get(POLICY, "failure") not in ("off", "failure", "always"):
        return [f"请修改 {file} 的 {POLICY}，可填 always、failure 或 off"]
    if name(env) == "disabled":
        return []
    if name(env) == "invalid":
        return [f"请修改 {file} 的 {SWITCH}，可填 {'、'.join(CHANNELS)}"]
    return [f"请在 {file} 填写 {key}" for key in channel(env).required
            if credentials and not env.get(key, "").strip()]


def probe(env, file, connect, getproxies, proxy_bypass):
    if name(env) == "disabled":
        return []
    adapter = channel(env)
    if not adapter.endpoint:
        return []
    target = urlsplit(adapter.endpoint)
    host = target.hostname
    if not host or target.scheme not in ("http", "https"):
        return [f"{adapter.label} 通知端点无效"]
    proxy = getproxies().get(target.scheme)
    via_proxy = proxy and not proxy_bypass(host)
    try:
        endpoint = proxy if via_proxy else adapter.endpoint
        connect(endpoint if "://" in endpoint else "http://" + endpoint, env.get("UCM_CA_BUNDLE"))
    except (OSError, ValueError, OverflowError):
        return [f"{adapter.label}{'代理' if via_proxy else '服务'}连接失败。检查宿主机到 "
                f"{host} 的网络及 {file} 的 {target.scheme}_proxy 和 no_proxy"]
    return []


def environment(env):
    # Never share model keys, build/publish tokens or another channel's credentials.
    allowed = {"PATH", "HOME", "LANG", "LC_ALL", "PYTHONUTF8", "SSL_CERT_FILE", SWITCH,
               *channel(env).required}
    return {key: value for key, value in env.items()
            if key in allowed or key.lower() in ("http_proxy", "https_proxy", "no_proxy")}


def receipt_matches(folder: Path, report, receipt):
    # Legacy receipts predate the channel field and were always from Xiaoluban.
    key = report.get("notificationChannel", DEFAULT)
    return (key in CHANNELS and CHANNELS[key].delivered == "confirmed"
            and receipt.get("channel", DEFAULT) == key and receipt.get("state") == "confirmed"
            and report.get("notification") == {"state": "confirmed", "policy": "always"}
            and (folder / "run-id").read_text().strip() == workspace.batch_id(folder)
            and (folder / "exit-code").read_text().strip() == str(report["exitCode"])
            and report["deliveryFinished"] >= report["finished"])


def session_policy(env):
    """Return only export names to the direct Docker launcher, never any values."""
    adapter = CHANNELS.get(name(env))
    enabled = adapter is not None and (not adapter.required or any(env.get(k) for k in adapter.required))
    return ("enabled" if enabled else "skip", *sorted(HOST_ONLY))


if __name__ == "__main__":
    import os
    print(*session_policy(os.environ))
