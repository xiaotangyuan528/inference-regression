"""Schedule one trial of the existing service on a site awaiting clock repair."""
import argparse
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import math
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen

ROOT = Path("/opt/inference-regression")
sys.path.insert(0, str(ROOT / "scripts/daily"))
import nightly_timer as timer
from nightly_timer import SERVICE, TIMER, require

CHINA = timezone(timedelta(hours=8))


def reference():
    url = "https://api.github.com/rate_limit?nightly=" + os.urandom(12).hex()
    request = Request(url, headers={"Cache-Control": "no-cache"})
    ctx = ssl.create_default_context(cafile=os.environ.get("UCM_CA_BUNDLE") or None)
    before = time.monotonic()
    with urlopen(request, timeout=15, context=ctx) as response:
        require(response.url == url and response.status == 200, "时间查询响应异常")
        stamp = parsedate_to_datetime(response.headers["Date"])
        require(stamp.tzinfo and int(response.headers.get("Age", "0")) == 0
                and time.monotonic() - before <= 10, "时间响应不可靠，请稍后重试")
        return stamp.timestamp()


def delay(target, trusted, local):
    seconds = math.ceil(target.timestamp() - trusted)
    require(60 <= seconds <= 86400, "目标须为未来 1 分钟至 24 小时内的北京时间")
    require(abs(local - trusted) < 12 * 3600, "主机时差过大，请先校时")
    predicted = datetime.fromtimestamp(local + seconds, CHINA)
    require(predicted.date() == target.date(), "主机预计取包日与目标日期不同，请先校时")
    return seconds, predicted


def snapshot(site):
    require(timer.prop("UnitFileState") == "disabled" and timer.prop("ActiveState") == "inactive"
            and timer.prop("SubState") == "dead", "仅允许使用已停用且空闲的定时器")
    timer.configure(ROOT, site, enable=False)
    path = timer.ONCE
    require(not path.parent.is_symlink(), "临时配置目录不能是符号链接")
    return timer.regular(path) if path.exists() else None


def schedule(site, target, arm):
    old = snapshot(site)
    trusted = reference()
    local = time.time()
    seconds, predicted = delay(target, trusted, local)
    print("目标北京时间", target.isoformat(), "按当前主机时间预计", predicted.isoformat(timespec="seconds"))
    if not arm:
        print("NIGHTLY_ONCE=ready 仅检查，未安排执行")
        return

    path = timer.ONCE
    body = (f"# kvclient nightly-once\n[Timer]\nOnCalendar=\nOnActiveSec={seconds}s\n"
            "RandomizedDelaySec=0\nAccuracySec=1s\nPersistent=false\nRemainAfterElapse=no\n").encode()
    if old:
        backup = Path(tempfile.mkdtemp(dir=site, prefix=".before-once-"))
        (backup / path.name).write_bytes(old)
        print("ONCE_BACKUP=" + str(backup), flush=True)
    require(timer.prop("ActiveState", SERVICE) in ("inactive", "failed")
            and timer.prop("ActiveState") == "inactive" and timer.prop("UnitFileState") == "disabled"
            and (timer.regular(path) if path.exists() else None) == old, "站点状态发生变化，未操作")
    path.parent.mkdir(parents=True, mode=0o755, exist_ok=True)
    timer.replace(path, body, 0o644)
    started = False
    try:
        timer.ctl("daemon-reload")
        require(timer.prop("DropInPaths") == str(path) and not timer.prop("TimersCalendar")
                and timer.prop("Unit") == SERVICE and timer.prop("ActiveState") == "inactive"
                and timer.prop("UnitFileState") == "disabled"
                and timer.prop("ActiveState", SERVICE) in ("inactive", "failed"),
                "未能切换为临时倒计时")
        started = True
        timer.ctl("start", TIMER)
        require(timer.prop("SubState") == "waiting", "倒计时未进入等待")
        print(timer.ctl("list-timers", "--all", "--no-pager", TIMER))
    except BaseException:
        if timer.regular(path) == body:
            if started:
                timer.ctl("stop", TIMER)
            if old is None:
                path.unlink()
            else:
                timer.replace(path, old, 0o644)
            timer.ctl("daemon-reload")
        raise
    print("NIGHTLY_ONCE=waiting", target.isoformat(), "仅本次开机有效，未启用每日任务")


def main():
    import fcntl
    import tc02_site as site

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--at", required=True, help="北京时间 YYYY-MM-DDTHH:MM")
    parser.add_argument("--environment", required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument("--arm", action="store_true", help="确认启动一次倒计时，省略时只检查")
    args = parser.parse_args()
    target = datetime.strptime(args.at, "%Y-%m-%dT%H:%M").replace(tzinfo=CHINA)
    require(os.geteuid() == 0, "请在宿主机以 root 运行")
    os.umask(0o077)
    folder = timer.site_layout.site_dir(ROOT)
    config = folder / "nightly.json"
    lock = os.open(folder, os.O_DIRECTORY | os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        site.verify(config)
        cfg = site.plans.load(config)
        site.validate_wheel_scope(cfg)
        require(cfg.get("environment") == args.environment and site.plans.execution_mode(cfg) == "script"
                and list(site.nightly.matrix.enabled_cases(cfg)) == [args.case], "环境、模式或用例不符")
        require(site.nightly_wheel.enabled(os.environ) and os.getenv("UCM_NOTIFY_WHEN") == "off",
                "请核对 Nightly 渠道与通知策略")
        site.nightly_wheel.check_policy(os.environ, args.environment)
        schedule(folder, target, args.arm)
    finally:
        os.close(lock)


if __name__ == "__main__":
    try:
        main()
    except (OSError, HTTPException, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(f"单次排期未完成，{exc}")
