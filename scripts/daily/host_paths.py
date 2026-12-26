"""Validate effective host paths without creating missing input or mount directories."""
import json
import os
from pathlib import Path
import shutil
import ssl
import socket
import sys
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

if __package__:
    from . import notification_channels as channels, site_layout, workspace
else:
    import notification_channels as channels
    import site_layout
    import workspace

XIAOLUBAN = channels.XIAOLUBAN

SITE = site_layout.site_dir() / "nightly.json"
ENV_FILE = SITE.with_name("daily.env")
DEFAULT_WORK = workspace.DEFAULT_WORK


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
        if not workspace.safe(path):
            raise ValueError("输出路径不能经过符号链接")
        while not parent.exists() and not parent.is_symlink():
            parent = parent.parent
        if not parent.stat().st_mode & 0o222:
            raise ValueError("目录不可写")
        if parent == Path(path.anchor):
            raise ValueError("数据盘目录不存在，请先核对挂载点，避免写入系统盘")
    if not parent.is_dir() or not os.access(parent, os.X_OK | (os.W_OK if output else os.R_OK)):
        raise ValueError("目录不存在或不可" + ("写" if output else "读"))
    return parent


def output_paths(env):
    work = env.get("UCM_DOCKER_WORK_ROOT") or DEFAULT_WORK
    archive = env.get("UCM_DAILY_ARCHIVE") or work
    return {"UCM_DOCKER_WORK_ROOT": work, "UCM_DAILY_ARCHIVE": archive}


def report_location(env, site=None):
    """Follow the same deployment root as the host controller. An explicit --archive bypasses this."""
    spec = None
    if site is not None and site.is_file():
        # The installed report helper runs as a separate Python process.
        tasks = str(Path(__file__).resolve().parents[2] / "tasks/daily")
        if tasks not in sys.path:
            sys.path.insert(0, tasks)
        import plans
        spec = plans.merged_setting(plans.read(site), "workspace")
    return workspace.resolved(env, spec).archive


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


def master_endpoint(path):
    """Share the same Mooncake endpoint between preflight and the optional local service."""
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(cfg, dict) or not isinstance(cfg.get("master_server_address"), str):
        raise ValueError("Missing Mooncake Master address")
    if int(cfg.get("local_buffer_size", 0)) <= 0 or cfg.get("client_server_address") or cfg.get("enable_ssd_offload"):
        raise ValueError("Expected in-process Mooncake with positive buffer and no SSD offload")
    host, port = cfg["master_server_address"].rsplit(":", 1)
    if not host or not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("Invalid Mooncake Master address or port")
    return host.strip("[]"), int(port)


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
    issues.extend(channels.probe(env, ENV_FILE, connect, getproxies, proxy_bypass))
    if issues:
        raise Problems(issues)
    if channels.name(env) == "disabled":
        print("通知已关闭，跳过通知连接检查。")
    if mode == "dsh" or (channels.name(env) in channels.CHANNELS and channels.channel(env).endpoint):
        print("启用的连接检查通过。尚未校验候选来源。")


def check_space(archive, minimum):
    parent = mount_dir(archive, output=True)
    available = shutil.disk_usage(parent).free
    if available < minimum * 2**30:
        raise ValueError(f"报告盘可用 {available / 2**30:.1f} GiB，要求至少 {minimum} GiB")
