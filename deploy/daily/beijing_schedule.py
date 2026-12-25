#!/usr/bin/env python3
"""Preview Beijing scheduling, or apply the repository's A5 time to the installed service."""
import argparse
import hashlib
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
import time
from urllib.request import Request, urlopen

BEIJING = timezone(timedelta(hours=8))
ROOT = Path("/opt/inference-regression")
SITE = Path("/etc/ucm-daily")
HELPER = "kvclient-beijing-clock.service"
UNIT = Path("/etc/systemd/system") / HELPER
STATE = Path("/var/lib/kvclient-beijing-clock")
A5_TIME = "03:00"
SLOT = "03:00"
PROGRAM = STATE / "beijing_schedule.py"
LAST = STATE / "last-dispatch"
FIRST = STATE / "first-day"
TIMER = "kvclient-daily.timer"
SERVICE = "kvclient-daily.service"
CLOCK_TOLERANCE = 120
GRACE = 300
EXTRA = Path("/run/systemd/system") / (TIMER + ".d") / "99-kvclient-beijing.conf"
ONCE = (b"# kvclient-beijing-clock\n[Timer]\nOnCalendar=\nOnActiveSec=\nOnActiveSec=1s\n"
        b"RandomizedDelaySec=0\nAccuracySec=1s\nPersistent=false\nRemainAfterElapse=no\n")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def reference():
    """Only the clock sample uses the network. Never set the OS clock or trust a stale response."""
    url = "https://api.github.com/rate_limit?nightly=" + os.urandom(12).hex()
    request = Request(url, headers={"Cache-Control": "no-cache"})
    try:
        context = ssl.create_default_context(cafile=os.environ.get("UCM_CA_BUNDLE") or None)
        start = time.monotonic()
        with urlopen(request, timeout=12, context=context) as response:
            rtt = time.monotonic() - start
            require(response.status == 200 and response.url == url and rtt < 10, "响应异常")
            require(response.headers.get("Age", "0") == "0", "时间响应已缓存")
            stamp = parsedate_to_datetime(response.headers["Date"])
            require(stamp.tzinfo is not None, "缺少时区")
            return stamp.astimezone(BEIJING) + timedelta(seconds=rtt / 2)
    except (OSError, ValueError, HTTPException, KeyError, TypeError, OverflowError) as exc:
        raise ValueError("可信校时失败。检查 GitHub 网络、https_proxy 和 UCM_CA_BUNDLE，未使用主机日期兜底") from exc


def use_slot(slot):
    global SLOT, LAST
    require(re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", slot), "无效的北京时间")
    SLOT = slot
    LAST = STATE / ("last-dispatch" if slot == "03:00" else "last-dispatch-" + slot.replace(":", ""))


def target(now, last="", *, running=False):
    """Planning is strictly prospective. A running scheduler can retry only within the same window."""
    hour, minute = map(int, SLOT.split(":"))
    at = now.astimezone(BEIJING).replace(hour=hour, minute=minute, second=0, microsecond=0)
    day = at.strftime("%Y%m%d")
    require(not last or last <= day, "已触发日期晚于可信日期，请核对本机调度记录")
    if last == day or now >= at + timedelta(seconds=GRACE if running else 0):
        at += timedelta(days=1)
    return at


def check_day(at, delta):
    # The stock framework takes the business day from its own wall clock in UTC+8.
    # Do not pass a guessed date, or alter its provenance, if those dates would disagree.
    estimated = at + timedelta(seconds=delta)
    margin = timedelta(seconds=GRACE + CLOCK_TOLERANCE)
    require((estimated - margin).date() == at.date() == (estimated + margin).date(),
            "触发时主机与北京时间的取包日可能不同。请先校准主机，避免取错包")
    return estimated


def route(now, delta, last="", *, running=False):
    if not running and SLOT == "03:00" and abs(delta) <= CLOCK_TOLERANCE:
        # The stock calendar follows the host. Reflect its actual next firing near 03:00.
        return "native", target(now + timedelta(seconds=delta)) - timedelta(seconds=delta)
    at = target(now, last, running=running)
    if running:
        first = datetime.strptime(FIRST.read_text().strip() + SLOT, "%Y%m%d%H:%M").replace(tzinfo=BEIJING)
        at = max(at, first)
    return "compensated", at


def describe(now, last="", *, running=False):
    delta = time.time() - now.timestamp()
    mode, at = route(now, delta, last, running=running)
    predicted = datetime.fromtimestamp(round(at.timestamp() + delta)).astimezone()
    hours, remain = divmod(round(abs(delta)), 3600)
    minutes, seconds = divmod(remain, 60)
    print(f"北京时间 {now.isoformat(timespec='seconds')}  主机偏差 {delta:+.0f} 秒"
          f"（{'快' if delta >= 0 else '慢'}约 {hours:02d}:{minutes:02d}:{seconds:02d}）")
    print(f"目标 每天 {SLOT} 北京时间  下次 {at.isoformat(timespec='seconds')}  "
          f"主机预计显示 {predicted.isoformat(timespec='seconds')}")
    check_day(at, delta)
    print(f"PLAN={mode} BUSINESS_DATE={at:%Y%m%d}")
    print("按原 Nightly 日历执行" if mode == "native" else "按北京时间计算倒计时，触发前再次核对日期")
    return mode, at


def ctl(*args):
    return subprocess.check_output(["systemctl", *args], text=True, timeout=40).strip()


def prop(unit, key):
    return ctl("show", "--property=" + key, "--value", unit)


def idle():
    return (prop(TIMER, "UnitFileState") == "disabled"
            and prop(TIMER, "ActiveState") == "inactive"
            and prop(SERVICE, "ActiveState") in ("inactive", "failed"))


def check_trial():
    # This separate, temporary smoke test may still be using the same cards.
    for name in ("kvclient-2min-test.service", "kvclient-2min-test.timer"):
        if prop(name, "LoadState") == "loaded":
            if prop(name, "ActiveState") in ("inactive", "failed"):
                continue
            if name.endswith(".timer") and prop(name, "SubState") == "elapsed":
                continue
            raise ValueError(f"临时试跑 {name} 尚未结束，请稍后再试")


def site_path(root):
    marker = root / ".daily-deps/layout.json"
    site = Path(json.loads(marker.read_bytes())["site"]) if marker.is_file() else SITE
    for path in (root, site):
        require(re.fullmatch(r"/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+", str(path))
                and path.resolve() == path, "请使用安装时的真实绝对目录")
    return site


def verify_site(root, site, *, running=False):
    """Reuse the installed site checks, including assignment and installed inputs."""
    daily = str(root / "scripts/daily")
    if daily not in sys.path:
        sys.path.insert(0, daily)
    import nightly_timer as timer
    import tc02_site as installed
    require(timer.site_layout.ROOT == root and timer.site_layout.site_dir(root) == site, "站点目录不匹配")
    filename = site / "nightly.json"
    installed.verify(filename)
    require(installed.nightly_wheel.enabled(os.environ), "需先把本站配置为 Nightly 渠道")
    # Enrollment is strict. A damaged peer at dispatch time belongs in the daily batch report.
    if not running:
        cfg = installed.plans.load(filename)
        if hasattr(installed, "validate_nightly_scope"):
            installed.validate_nightly_scope(cfg, os.environ)
            timer.check_budget(cfg)
        else:
            installed.validate_wheel_scope(cfg)
            installed.nightly_wheel.check_policy(os.environ, cfg.get("environment"))
    return timer


def last_day():
    if not LAST.exists():
        return ""
    day = LAST.read_text().strip()
    require(re.fullmatch(r"[0-9]{8}", day), "调度日期记录异常")
    return day


def cleanup():
    """Only retire this helper's runtime override, never the site's previous timer or a live job."""
    if EXTRA.is_symlink() or EXTRA.exists():
        require(not EXTRA.is_symlink() and not EXTRA.parent.is_symlink() and EXTRA.read_bytes() == ONCE,
                f"未识别的覆盖配置，已保留 {EXTRA}")
        if prop(TIMER, "ActiveState") == "inactive":
            EXTRA.unlink()
            ctl("daemon-reload")


def dispatch(timer, root, site, day):
    """Dispatch via the original timer, retaining real trigger evidence and Nightly waiting."""
    require(idle(), "已有排期或服务正在运行，未重复触发")
    check_trial()
    timer.configure(root, site)
    require(not EXTRA.parent.is_symlink(), "临时配置目录不能是符号链接")
    paths = {str(EXTRA)}
    if timer.ONCE.exists():
        paths.add(str(timer.ONCE))
    EXTRA.parent.mkdir(mode=0o755, exist_ok=True)
    with EXTRA.open("xb") as stream:
        stream.write(ONCE)
    try:
        ctl("daemon-reload")
        require(idle() and set(prop(TIMER, "DropInPaths").split()) == paths and not prop(SERVICE, "DropInPaths")
                and not prop(TIMER, "TimersCalendar") and prop(TIMER, "TimersMonotonic")
                and prop(TIMER, "Unit") == SERVICE
                and timer.regular(EXTRA) == ONCE, "未能核对本轮定时器")
        now = reference()
        at = target(now, last_day(), running=True)
        require(at.strftime("%Y%m%d") == day and at <= now, "已经触发或超出北京时间执行窗口")
        check_day(at, time.time() - now.timestamp())
        require(idle(), "触发前服务状态发生变化，保留已有任务")
        # Reserve the date before contacting systemd. An ambiguous reply must not start a second job.
        timer.replace(LAST, (day + "\n").encode(), 0o600)
        ctl("start", TIMER)
        print(f"DISPATCHED={day} TIMER={TIMER}，实际运行结果见 {SERVICE}")
    finally:
        cleanup()


def notify(at):
    address = os.environ["NOTIFY_SOCKET"]
    if address.startswith("@"):
        address = "\0" + address[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.sendto(f"READY=1\nSTATUS=Beijing {SLOT} target {at.isoformat()}".encode(), address)


def serve(root, site):
    """Relative sleeps tolerate timezone changes and wall-clock corrections, including after boot."""
    settings = (site / "daily.env").stat()
    while True:
        cleanup()
        require(prop(TIMER, "UnitFileState") == "disabled", "原定时器已启用，已停止补偿触发")
        current = (site / "daily.env").stat()
        require((settings.st_ino, settings.st_mtime_ns) == (current.st_ino, current.st_mtime_ns),
                "站点配置已变化，重启补偿服务后再检查")
        now = reference()
        _, at = describe(now, last_day(), running=True)
        notify(at)
        seconds = (at - now).total_seconds()
        if seconds > 0:
            # Retire the override soon after the service exits, without polling GitHub every minute.
            remaining = min(seconds, 3600)
            while remaining > 0:
                delay = min(remaining, 60) if EXTRA.exists() else remaining
                time.sleep(delay)
                remaining -= delay
                if EXTRA.exists():
                    cleanup()
            continue
        timer = verify_site(root, site, running=True)
        dispatch(timer, root, site, at.strftime("%Y%m%d"))


def unit_text(root, site, slot=None):
    slot = slot or SLOT
    setting = "" if slot == "03:00" else f"Environment=KVCLIENT_BEIJING_TIME={slot}\n"
    return f"""# KV Client Beijing clock
[Unit]
Description=KV Client Nightly at {slot} Beijing (clock offset)
Wants=network-online.target
After=network-online.target

[Service]
Type=notify
TimeoutStartSec=30s
WorkingDirectory={root}
EnvironmentFile={site}/daily.env
{setting}UMask=0077
ExecStart=/usr/bin/python3 -I -B -u {PROGRAM} _serve --root {root}
Restart=on-failure
RestartSec=60s

[Install]
WantedBy=multi-user.target
""".encode()


def secure(path, mode=None):
    require(path.is_file() and not path.is_symlink() and path.stat().st_uid == 0
            and not path.stat().st_mode & 0o022 and (mode is None or path.stat().st_mode & 0o777 == mode),
            f"请检查文件属主、权限和路径 {path}")


def managed(root, site):
    secure(UNIT)
    secure(PROGRAM)
    require(UNIT.read_bytes() == unit_text(root, site) and not prop(HELPER, "DropInPaths")
            and prop(HELPER, "FragmentPath") == str(UNIT), "存在其他定时设置，已保留")


def helper_enabled():
    return prop(HELPER, "ActiveState") == "active" and prop(HELPER, "UnitFileState") == "enabled"


def enable(root, site, mode):
    timer = verify_site(root, site)
    if UNIT.exists() or UNIT.is_symlink():
        managed(root, site)
        if helper_enabled():
            require(prop(TIMER, "UnitFileState") == "disabled", "原定时器也已启用，请检查排期冲突")
            require(PROGRAM.read_bytes() == Path(__file__).read_bytes(), "已有其他版本的补偿服务在运行，已保留")
            print("BEIJING_TIMER=waiting 已启用时间补偿，未重复设置")
            return
        require(prop(HELPER, "UnitFileState") == "disabled" and prop(HELPER, "ActiveState") in ("inactive", "failed"),
                "补偿服务处于非空闲状态，请检查后重试")
    check_trial()
    if mode == "native":
        require(last_day() < target(datetime.now(BEIJING)).strftime("%Y%m%d"),
                "今天已触发补偿任务，请等主机时间过 03:00 后再切换")
        timer.main(["enable-nightly"])
        return
    require(idle(), "存在启用的定时器、原有排期或正在运行的服务，已保留")
    cleanup()
    timer.configure(root, site)
    require(not STATE.is_symlink() and (not STATE.exists() or STATE.stat().st_uid == 0
            and not STATE.stat().st_mode & 0o077), f"检查调度目录 {STATE}")
    STATE.mkdir(mode=0o700, exist_ok=True)
    code = Path(__file__).read_bytes()
    created = []
    activated = False
    try:
        for path, data, permissions in ((PROGRAM, code, 0o600), (UNIT, unit_text(root, site), 0o644)):
            if path.exists() or path.is_symlink():
                secure(path)
                require(path.read_bytes() == data, f"已有不同版本，保留 {path}")
            else:
                with path.open("xb") as stream:
                    created.append(path)
                    stream.write(data)
                path.chmod(permissions)
        ctl("daemon-reload")
        managed(root, site)
        require(prop(HELPER, "UnitFileState") == "disabled" and prop(HELPER, "ActiveState") in ("inactive", "failed")
                and idle(), "服务状态已变化，未接管现有排期")
        current_mode, at = describe(reference(), last_day())
        require(current_mode == mode, "主机时间在设置期间发生变化，请重新预览")
        timer.replace(FIRST, f"{at:%Y%m%d}\n".encode(), 0o600)
        activated = True
        ctl("enable", "--now", HELPER)
        require(helper_enabled(), "时间补偿服务启动失败")
    except BaseException:
        if activated:
            ctl("disable", "--now", HELPER)
        for path in reversed(created):
            path.unlink()
        ctl("daemon-reload")
        raise
    print(f"BEIJING_TIMER=waiting 北京时间每天 {SLOT}，查看 journalctl -u {HELPER}")


def apply_a5(root, site):
    """Change the existing managed helper in place. Preserve both the clock and today's old receipt."""
    import tempfile
    timer = verify_site(root, site)
    require(json.loads((site / "nightly.json").read_bytes()).get("environment") == "a5", "仅限 A5 站点")
    require(idle() and prop(HELPER, "UnitFileState") == "enabled", "需要已启用的补偿服务和空闲的每日任务")
    check_trial()
    managed(root, site)
    cleanup()
    timer.configure(root, site)
    old, unit = PROGRAM.read_bytes(), UNIT.read_bytes()
    new = Path(__file__).read_bytes()
    previous = old.replace(f'A5_TIME = "{SLOT}"'.encode(), f'A5_TIME = "{A5_TIME}"'.encode(), 1)
    released = {
        "ab1000ec5088c4bb082b1dde984c5eaf32824e4f8f31dc1fc1a80d93e936bde9",
        "0264e0ce7bdf8681080aa0da27a092913ae7a10cf35ea1bf92018ae675ed12c9",
        "26fad77ddd62cccbe98c9aec0a87020bfd55968df778a3550d7995c6ca6d6533",
    }
    require(previous == new or hashlib.sha256(old).hexdigest() in released,
            "当前调度器版本未识别，保留现状")
    use_slot(A5_TIME)
    now = reference()
    _, at = describe(now, last_day(), running=True)
    require(at > now, "已进入触发时间，请核对排期，未修改")
    backup = Path(tempfile.mkdtemp(prefix="before-slot-", dir=STATE))
    (backup / PROGRAM.name).write_bytes(old)
    (backup / UNIT.name).write_bytes(unit)
    print(f"CLOCK_BACKUP={backup}", flush=True)
    ctl("stop", HELPER)
    try:
        require(idle(), "当前已有任务")
        timer.replace(PROGRAM, new, 0o700)
        timer.replace(UNIT, unit_text(root, site), 0o644)
        ctl("daemon-reload")
        ctl("start", HELPER)
        status = prop(HELPER, "StatusText")
        require(helper_enabled() and status == f"Beijing {SLOT} target {at.isoformat()}", "未核对到预期排期")
    except BaseException:
        ctl("stop", HELPER)
        timer.replace(PROGRAM, old, 0o700)
        timer.replace(UNIT, unit, 0o644)
        ctl("daemon-reload")
        ctl("start", HELPER)
        raise
    print("BEIJING_TIMER=waiting", status)


def state():
    for unit in (TIMER, SERVICE, HELPER):
        if unit == HELPER and not UNIT.exists():
            print(HELPER, "未安装")
            continue
        print(unit, prop(unit, "ActiveState"), prop(unit, "UnitFileState"))
        if unit == TIMER:
            calendar = prop(unit, "TimersCalendar")
            countdown = prop(unit, "TimersMonotonic")
            if calendar:
                print("已加载的日历设置", calendar)
            if countdown:
                print("已加载的倒计时设置", countdown)
        if unit == HELPER and helper_enabled():
            print(prop(HELPER, "StatusText"))
    if prop(TIMER, "ActiveState") == "active":
        print(ctl("list-timers", "--all", "--no-pager", TIMER))
    if prop(TIMER, "DropInPaths"):
        print("已有定时器覆盖配置", prop(TIMER, "DropInPaths"))
    if LAST.exists():
        print("最近一次补偿调度登记日", last_day(), "用例结果请核对原服务日志")


def main(args=None):
    parser = argparse.ArgumentParser(description="北京时间定时看护。默认仅预览，安装后才可显式启用。")
    parser.add_argument("action", nargs="?", default="plan", choices=("plan", "enable", "status", "disable", "apply-a5", "_serve"))
    parser.add_argument("--root", type=Path, default=ROOT, help="已安装的框架绝对路径")
    parser.add_argument("--site-env", action="store_true", help=argparse.SUPPRESS)
    opts = parser.parse_args(args)
    root = opts.root
    site = site_path(root)
    env_file = site / "daily.env"
    if UNIT.is_file():
        match = re.search(rb"^Environment=KVCLIENT_BEIJING_TIME=(\d\d:\d\d)$", UNIT.read_bytes(), re.M)
        use_slot(match[1].decode("ascii") if match else "03:00")
    if opts.action == "plan" and not env_file.exists():
        if Path("/run/systemd/system").is_dir() and prop(TIMER, "LoadState") == "loaded":
            state()
            print("发现已有定时器，请先核对安装目录和站点配置")
        else:
            print("未发现已安装的看护站点")
        describe(reference())
        print("PREINSTALL=ready 安装前预览，未创建服务或定时器")
        return 0
    require(os.geteuid() == 0, "请在宿主机上以 root 核对已安装站点")
    if opts.action == "status":
        state()
        return 0
    if opts.action == "disable":
        managed(root, site)
        require(not EXTRA.exists() or prop(TIMER, "ActiveState") == "inactive",
                "本轮已进入触发或执行阶段，请在服务结束后停用")
        ctl("disable", "--now", HELPER)
        cleanup()
        print("已停用北京时间补偿服务，不停止运行中的推理任务")
        return 0
    secure(env_file, 0o600)
    if opts.action == "_serve":
        require(Path(__file__).resolve() == PROGRAM, "内部入口仅由已安装的服务使用")
        serve(root, site)
        return 0
    if not opts.site_env:
        # Let systemd read site secrets without parsing them as shell code or passing them in argv.
        return subprocess.run(["systemd-run", "--wait", "--quiet", "--collect", "--pipe",
                               "-p", f"EnvironmentFile={env_file}", "-p", f"WorkingDirectory={root}",
                               "-p", "UMask=0077", "/usr/bin/python3", "-I", "-B", "-u",
                               str(Path(__file__).resolve()), opts.action, "--root", str(root), "--site-env"]).returncode
    state()
    if opts.action == "apply-a5":
        import fcntl
        with env_file.open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            apply_a5(root, site)
        return 0
    mode, _ = describe(reference(), last_day(), running=UNIT.exists() and helper_enabled())
    if opts.action == "plan":
        timer = verify_site(root, site)
        if UNIT.exists() and helper_enabled():
            managed(root, site)
            require(prop(TIMER, "UnitFileState") == "disabled", "原定时器也已启用，请检查排期冲突")
        elif idle():
            timer.configure(root, site)
            check_trial()
        elif mode == "compensated":
            print("原定时器或服务非空闲，保留原状态。待空闲后再启用。")
        print("CHECK_ONLY 仅预览，未修改时钟、站点或定时器")
        return 0
    import fcntl
    with env_file.open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        enable(root, site, mode)
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, ImportError, OverflowError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"北京时间调度未完成，{exc}")
