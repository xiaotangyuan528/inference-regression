"""Adopt the existing daily unit for Nightly on an explicit operator request."""
from datetime import timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen

import site_layout
from scheduler_evidence import SERVICE, TIMER

SYSTEM = Path("/etc/systemd/system")
ONCE = Path("/run/systemd/system") / (TIMER + ".d") / "90-nightly-once.conf"
ONCE_BODY = (rb"# kvclient nightly-once\n\[Timer\]\nOnCalendar=\nOnActiveSec=[1-9][0-9]*s\n"
             rb"RandomizedDelaySec=0\nAccuracySec=1s\nPersistent=false\nRemainAfterElapse=no\n")
MAX_SKEW = 120


def require(condition, error):
    if not condition:
        raise ValueError(error)


def clock_check():
    """Compare absolute time via the site's verified network path, without setting the clock."""
    url = "https://api.github.com/rate_limit?nightly=" + os.urandom(12).hex()
    request = Request(url, headers={"Cache-Control": "no-cache"})
    try:
        context = ssl.create_default_context(cafile=os.environ.get("UCM_CA_BUNDLE") or None)
        with urlopen(request, timeout=20, context=context) as response:
            require(response.url == url and response.status == 200, "时间查询响应异常")
            stamp = parsedate_to_datetime(response.headers["Date"])
            require(stamp.tzinfo is not None, "时间响应缺少时区")
    except (OSError, HTTPException, ValueError, TypeError, KeyError, OverflowError) as exc:
        raise ValueError("无法通过可信 HTTPS 校时，请核对 daily.env 中的代理和 UCM_CA_BUNDLE") from exc
    delta = time.time() - stamp.timestamp()
    require(abs(delta) <= MAX_SKEW,
            f"主机比 GitHub {'快' if delta > 0 else '慢'}约 {abs(delta):.0f} 秒。请管理员校准系统时间和 NTP 后重试，未更改定时器。")
    print(f"CLOCK_OK offset_seconds={delta:.0f} 北京时间 {stamp.astimezone(timezone(timedelta(hours=8))).isoformat()}")


def ctl(*args):
    return subprocess.check_output(["systemctl", *args], text=True, timeout=30).strip()


def prop(name, unit=TIMER):
    return ctl("show", "--property=" + name, "--value", unit)


def regular(path):
    require(path.is_file() and not path.is_symlink(), f"请核对普通文件 {path}")
    return path.read_bytes()


def replace(path, body, mode):
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        temp = Path(directory) / "new"
        temp.write_bytes(body)
        temp.chmod(mode)
        temp.replace(path)


def waiting():
    require(prop("ActiveState") == "active" and prop("SubState") == "waiting"
            and prop("UnitFileState") == "enabled" and prop("Unit") == SERVICE
            and not prop("DropInPaths") and prop("NextElapseUSecRealtime") not in ("", "n/a", "0"),
            "定时器未进入每日等待状态，请核对 systemctl status kvclient-daily.timer")
    print("NIGHTLY_TIMER=waiting 北京时间每天 03:00，主机下次触发时间", prop("NextElapseUSecRealtime"))


def configure(root, site, *, enable=False):
    # Refuse custom units and live jobs. Only the exact expired one-shot from this project is retired.
    require(site_layout.site_dir(root) == site, "站点目录与安装记录不一致")
    unit = SYSTEM / TIMER
    marker = site_layout.marker(root)
    one = regular(ONCE) if ONCE.exists() or ONCE.is_symlink() else None
    require(one is None or (not ONCE.parent.is_symlink() and re.fullmatch(ONCE_BODY, one)),
            f"未识别的临时定时设置，保留 {ONCE}")
    require(prop("DropInPaths") == (str(ONCE) if one else "") and not prop("DropInPaths", SERVICE),
            "存在其他 systemd 覆盖配置，请先核对 systemctl cat kvclient-daily.timer kvclient-daily.service")
    for name in (SERVICE, TIMER):
        path = SYSTEM / name
        require(prop("FragmentPath", name) == str(path) and regular(path) == site_layout.render(root, site, name).encode(),
                f"站点单元或实际加载路径与已安装模板不一致，保留 {path}")
    require(prop("ActiveState", SERVICE) in ("inactive", "failed"), "每日服务正在运行，请结束后再试")
    previous = regular(unit)
    desired = regular(root / "deploy/daily/kvclient-nightly.timer")
    state = prop("ActiveState")
    was_enabled = prop("UnitFileState")
    require(was_enabled in ("disabled", "enabled"), "定时器状态不支持自动切换")
    if state == "active" and previous == desired and not one and was_enabled == "enabled":
        waiting()
        return
    require(state in ("inactive", "failed"), "定时器仍在运行，请等本轮完成或由管理员在维护窗口停用")
    old = regular(marker) if marker.exists() else None
    binding = json.loads(old) if old else dict(root=str(root), site=str(site))
    require(binding.get("schedule") in (None, "nightly"), "未知的定时策略，未修改")
    if not enable:
        print("NIGHTLY_TIMER=ready 只检查，未改动定时器")
        return
    binding["schedule"] = "nightly"
    updated = (json.dumps(binding) + "\n").encode()
    backup = Path(tempfile.mkdtemp(prefix=".before-timer-", dir=site))
    print(f"TIMER_BACKUP={backup}", flush=True)
    for name, value in ((TIMER, previous), ("layout.json", old), (ONCE.name, one)):
        if value is not None:
            (backup / name).write_bytes(value)
    (backup / "state").write_text(was_enabled + "\n")
    require(regular(unit) == previous and (regular(marker) if marker.exists() else None) == old
            and (regular(ONCE) if ONCE.exists() else None) == one and prop("ActiveState") == state
            and prop("ActiveState", SERVICE) in ("inactive", "failed"), "部署状态发生变化，未写入")
    started = enabled = False
    try:
        if one:
            ONCE.unlink()
        if previous != desired:
            replace(marker, updated, 0o600)
            replace(unit, desired, 0o644)
        ctl("daemon-reload")
        require(not prop("DropInPaths") and prop("Unit") == SERVICE and prop("TimersCalendar")
                and site_layout.render(root, site, TIMER).encode() == regular(unit) == desired,
                "系统没有正确加载新的定时器")
        if was_enabled == "disabled":
            enabled = True
            ctl("enable", TIMER)
        started = True
        ctl("start", TIMER)
        waiting()
    except BaseException:
        if started:
            ctl("stop", TIMER)
        if enabled:
            ctl("disable", TIMER)
        if previous != desired:
            replace(unit, previous, 0o644)
            if old is None:
                marker.unlink(missing_ok=True)
            else:
                replace(marker, old, 0o600)
        if one and not ONCE.exists():
            replace(ONCE, one, 0o644)
        ctl("daemon-reload")
        raise


def timeout_seconds(text):
    """Parse systemctl show's formatted TimeoutStartUSec without using host locale."""
    if text == "infinity":
        return float("inf")
    units = {"w": 604800, "d": 86400, "h": 3600, "min": 60, "s": 1, "ms": .001, "us": .000001}
    total = 0
    for token in text.replace("µ", "u").split():
        part = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)(min|ms|us|w|d|h|s)", token)
        require(part is not None, "无法识别 systemd 的 TimeoutStartUSec，请核对实际服务时限")
        total += float(part[1]) * units[part[2]]
    require(total > 0, "没有可用的服务启动时限")
    return total


def check_budget(cfg):
    import nightly
    rows = {name: {**cfg["defaults"], **cfg["cases"][name]} for name in nightly.matrix.enabled_cases(cfg)}
    requested = nightly.batch_limits(rows, cfg)["configuredSeconds"]
    limit = timeout_seconds(prop("TimeoutStartUSec", SERVICE))
    require(requested < limit, f"串行任务及等包需要 {requested} 秒，实际服务时限 {limit:g} 秒，未改动定时器")
    print(f"已核对服务时限 {limit:g} 秒，等包和串行执行预算 {requested} 秒。")


def main(args):
    require(args in (["check-nightly"], ["enable-nightly"]), "请使用 tc02.sh check-nightly 或 enable-nightly")
    import tc02_site as site
    root = site_layout.ROOT
    folder = site_layout.site_dir(root)
    config = folder / "nightly.json"
    site.verify(config)
    cfg = site.plans.load(config)
    require(site.nightly_wheel.enabled(os.environ), "站点尚未选择 Nightly，请先运行 tc02.sh settings --nightly")
    site.validate_nightly_scope(cfg, os.environ)
    check_budget(cfg)
    clock_check()
    configure(root, folder, enable=args == ["enable-nightly"])


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f"定时器操作未完成，{error}")
