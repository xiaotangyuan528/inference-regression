"""Validate effective host paths without creating missing input or mount directories."""
import os
from pathlib import Path
import shutil
import ssl
import socket
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

SITE = Path("/etc/ucm-daily/nightly.json")
ENV_FILE = SITE.with_name("daily.env")
DEFAULT_WORK = "/data/zsx"
XIAOLUBAN = "http://xiaoluban.rnd.huawei.com:80/"


class Problems(ValueError):
    """Only operator-safe remediation messages belong in this list."""

    def __init__(self, issues):
        self.issues = list(dict.fromkeys(issues))
        super().__init__("\n".join(self.issues))


def mount_dir(value, *, output=False):
    """Return the existing directory or the nearest writable parent for generated outputs."""
    path = Path(value)
    if (not path.is_absolute() or ".." in path.parts or ":" in str(path)
            or not str(path).isprintable() or path == Path(path.anchor)):
        raise ValueError("需要 Docker 可挂载的绝对目录，不能使用根目录、冒号或 ..")
    parent = path
    if output:
        while not parent.exists() and not parent.is_symlink():
            parent = parent.parent
        if parent == Path(path.anchor):
            raise ValueError("数据盘目录不存在，请先核对挂载点，避免写入系统盘")
    if not parent.is_dir() or not os.access(parent, os.X_OK | (os.W_OK if output else os.R_OK)):
        raise ValueError("目录不存在或不可" + ("写" if output else "读"))
    return parent


def output_paths(env):
    work = env.get("UCM_DOCKER_WORK_ROOT") or DEFAULT_WORK
    archive = env.get("UCM_DAILY_ARCHIVE") or str(Path(work) / "reports/ucm-daily")
    return {"UCM_DOCKER_WORK_ROOT": work, "UCM_DAILY_ARCHIVE": archive}


def check_outputs(env):
    paths = output_paths(env)
    issues = []
    for key, value in paths.items():
        try:
            mount_dir(value, output=True)
        except (OSError, ValueError) as exc:
            issues.append(f"{value} 无法用作输出目录（{exc}）。检查挂载和权限，或修改 {ENV_FILE} 的 {key}")
    if issues:
        raise Problems(issues)
    return Path(paths["UCM_DAILY_ARCHIVE"])


def check_ca(env):
    ca = env.get("UCM_CA_BUNDLE")
    if ca:
        try:
            path = Path(ca)
            if not path.is_absolute() or not path.is_file() or ":" in ca:
                raise ValueError
            ssl.create_default_context(cafile=str(path))
        except (OSError, ValueError):
            raise Problems([f"无法读取可信 CA 文件 {ca}。在 {ENV_FILE} 的 UCM_CA_BUNDLE "
                            "填写包含所需证书的 PEM 文件绝对路径，使用系统证书时删除该项"]) from None


def connect(endpoint, ca=None):
    """Test DNS, TCP and, for HTTPS, the handshake without sending a request or a key."""
    target = urlsplit(endpoint)
    tls = target.scheme == "https"
    with socket.create_connection((target.hostname, target.port or (443 if tls else 80)), timeout=5) as sock:
        if tls:
            context = ssl.create_default_context(cafile=ca or None)
            with context.wrap_socket(sock, server_hostname=target.hostname):
                pass


def check_connections(env, *, mode="dsh"):
    """The DSH gateway connects directly. urllib may use the site's proxy for the notifier."""
    issues = []
    if mode == "dsh":
        try:
            connect(env["UCM_DSH_UPSTREAM"], env.get("UCM_CA_BUNDLE"))
        except (OSError, ValueError, OverflowError):
            issues.append(f"DSH 服务连接或证书检查失败。请检查 {ENV_FILE} 的 UCM_DSH_UPSTREAM、UCM_CA_BUNDLE 和路由")
    if env.get("UCM_NOTIFY_WHEN", "failure") != "off":
        proxy = getproxies().get("http")
        via_proxy = proxy and not proxy_bypass(urlsplit(XIAOLUBAN).hostname)
        try:
            endpoint = proxy if via_proxy else XIAOLUBAN
            connect(endpoint if "://" in endpoint else "http://" + endpoint, env.get("UCM_CA_BUNDLE"))
        except (OSError, ValueError, OverflowError):
            issues.append(f"小鲁班{'代理' if via_proxy else '服务'}连接失败。检查宿主机到 "
                          f"{urlsplit(XIAOLUBAN).hostname} 的网络及 {ENV_FILE} 的 http_proxy 和 no_proxy")
    if issues:
        raise Problems(issues)
    if env.get("UCM_NOTIFY_WHEN", "failure") == "off":
        print("小鲁班通知已关闭，跳过通知连接检查。")
    if mode == "dsh" or env.get("UCM_NOTIFY_WHEN", "failure") != "off":
        print("已启用的模型网关和通知连接检查通过。尚未校验候选来源。")


def check_space(archive, minimum):
    parent = mount_dir(archive, output=True)
    available = shutil.disk_usage(parent).free
    if available < minimum * 2**30:
        raise ValueError(f"报告盘可用 {available / 2**30:.1f} GiB，要求至少 {minimum} GiB")
