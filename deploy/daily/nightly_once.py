"""Arm one run of the installed Nightly timer, without changing the system clock."""
import argparse
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import math
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path("/opt/inference-regression")
SITE = Path("/etc/ucm-daily")
ENV = SITE / "daily.env"
CONFIG = SITE / "nightly.json"
TIMER = "kvclient-daily.timer"
SERVICE = "kvclient-daily.service"
OVERRIDE = Path("/run/systemd/system") / (TIMER + ".d") / "90-nightly-once.conf"
CHINA = timezone(timedelta(hours=8))
PYTHON = "/usr/bin/python3"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def call(*args, capture=False, timeout=60):
    return subprocess.run(args, check=True, timeout=timeout,
                          stdout=subprocess.PIPE if capture else None).stdout


def ctl(*args):
    return call("systemctl", *args, capture=True).decode().strip()


def prop(unit, key):
    return ctl("show", "-p", key, "--value", unit)


def available():
    require(prop(SERVICE, "ActiveState") in ("inactive", "failed"), "已有看护服务运行中")
    require(prop(TIMER, "UnitFileState") == "disabled" and prop(TIMER, "ActiveState") == "inactive",
            "只允许为当前未启用、未运行的定时器安排一次任务。请先核对 systemctl list-timers --all")
    require(not prop(TIMER, "DropInPaths") and not OVERRIDE.exists(), "定时器已有额外设置，未覆盖")
    require(not prop(SERVICE, "DropInPaths"), "服务已有额外设置，需核对后再运行")


def get_anchor(chain, pin):
    require(re.fullmatch("[0-9a-f]{64}", pin), "需要独立确认的 SHA-256 证书指纹")
    for pem in re.findall(rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", chain, re.S):
        der = ssl.PEM_cert_to_DER_cert(pem.decode("ascii"))
        if hashlib.sha256(der).hexdigest() == pin:
            return ssl.DER_cert_to_PEM_cert(der).encode("ascii")
    raise ValueError("代理未提供与独立指纹匹配的证书，未信任新证书")


def setup_ca(pin):
    # Bootstrap only the independently pinned public certificate, with no credentials.
    chain = call("curl", "-q", "-kfsS", "--proto", "=https", "--max-time", "20",
                 "-o", "/dev/null", "-w", "%{certs}", "https://api.github.com/", capture=True)
    anchor = get_anchor(chain, pin)
    dest = SITE / ("nightly-ca-" + pin[:16] + ".pem")
    require(not dest.is_symlink(), "证书位置为链接")
    if dest.exists():
        require(dest.is_file() and dest.read_bytes() == anchor, "已有证书内容不符，未覆盖")
    else:
        with dest.open("xb") as out:
            out.write(anchor)
    ssl.create_default_context(cafile=str(dest))
    print("CA_PIN=verified", dest, flush=True)
    return dest


def reference_time():
    # A unique request avoids cached Date responses. Never use the unverified bootstrap response.
    url = "https://api.github.com/rate_limit?nightly=" + os.urandom(12).hex()
    request = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
    context = ssl.create_default_context(cafile=os.environ["UCM_CA_BUNDLE"])
    with urllib.request.urlopen(request, timeout=20, context=context) as response:
        require(response.url == url and response.status == 200, "无法读取 GitHub 时间")
        stamp = parsedate_to_datetime(response.headers["Date"])
        require(stamp.tzinfo is not None, "GitHub 日期缺少时区")
        return stamp.timestamp()


def check_site(environment, case, verify_day, ca):
    """Runs in a transient preflight process with systemd parsing the site's EnvironmentFile."""
    require(os.environ.get("UCM_CA_BUNDLE") == ca, "服务未读取指定的 CA")
    os.environ["SSL_CERT_FILE"] = ca
    sys.path.insert(0, str(ROOT / "scripts/daily"))
    import nightly
    import nightly_wheel
    import tc02_site
    cfg = nightly.plans.load(CONFIG)
    require(cfg.get("environment") == environment and nightly.plans.execution_mode(cfg) == "script"
            and list(nightly.matrix.enabled_cases(cfg)) == [case], "环境、模式或用例与本次目标不符")
    require(nightly_wheel.enabled(os.environ) and os.getenv("UCM_NOTIFY_WHEN") == "off",
            "站点需要 Nightly 且关闭通知")
    nightly_wheel.check_policy(os.environ, environment)
    tc02_site.verify(CONFIG, "manual")
    row = nightly.expand_case(cfg, case)
    _, size = nightly.preflight.check_model(row, case, str(CONFIG))
    meta = call("docker", "image", "inspect", row["image"], "--format",
                "{{.Id}} {{.Os}}/{{.Architecture}}", capture=True).decode().strip()
    require(meta == row["image"] + " linux/arm64", "固定的 ARM64 成品镜像不匹配")
    print("SITE_READY", environment, case, "script", meta, "权重 %.2f GiB" % (size / 2**30), flush=True)
    print("只验下载，不安装、不占卡、不作为今晚选包结果", verify_day, flush=True)
    candidate = nightly_wheel.resolve(verify_day, environment)
    require(candidate.get("downloadTlsVerified", True), "取包证书未通过")
    with tempfile.TemporaryDirectory() as tmp:
        verified = nightly_wheel.stage(candidate["candidates"]["wheel"], Path(tmp) / "wheel", candidate["source"])
        require(verified, "附件证书未通过")
    print("TLS_AND_WHEEL=verified", flush=True)
    print("GITHUB_TIME=" + str(int(reference_time())), flush=True)


def delay_seconds(target, reference, local):
    seconds = math.ceil(target.timestamp() - reference)
    require(60 <= seconds <= 24 * 3600, "请指定未来 1 分钟到 24 小时内的北京时间")
    require(abs(local - reference) < 12 * 3600, "主机时钟偏差超过 12 小时")
    require(datetime.fromtimestamp(local + seconds, CHINA).date() == target.date(),
            "预计触发时主机业务日与目标不一致，无法安全选包")
    return seconds


def dropin(seconds):
    # The empty assignment resets the old daily calendar. This delay uses the monotonic clock.
    return ("# kvclient nightly-once\n[Timer]\nOnCalendar=\nOnActiveSec=%ds\n"
            "RandomizedDelaySec=0\nAccuracySec=1s\nPersistent=false\nRemainAfterElapse=no\n" % seconds)


def arm(seconds):
    available()
    OVERRIDE.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    body = dropin(seconds)
    with OVERRIDE.open("x") as stream:
        stream.write(body)
    started = False
    try:
        ctl("daemon-reload")
        require(prop(TIMER, "DropInPaths") == str(OVERRIDE) and not prop(TIMER, "TimersCalendar")
                and prop(TIMER, "Unit") == SERVICE, "定时器覆盖未正确加载")
        ctl("start", TIMER)
        started = True
        require(prop(TIMER, "SubState") == "waiting", "定时器未进入等待状态")
        print(ctl("list-timers", "--all", "--no-pager", TIMER))
    except BaseException:
        if started:
            ctl("stop", TIMER)
        if OVERRIDE.read_text() == body:
            OVERRIDE.unlink()
            ctl("daemon-reload")
        raise


def prepare(args):
    require(os.geteuid() == 0, "需要在宿主机以 root 运行")
    os.umask(0o077)
    os.chdir(ROOT)
    target = datetime.strptime(args.at, "%Y-%m-%dT%H:%M").replace(tzinfo=CHINA)
    datetime.strptime(args.verify_day, "%Y%m%d")
    available()
    for unit in (SERVICE, TIMER):
        call(PYTHON, "scripts/daily/site_layout.py", "verify", unit)
    require(not ENV.is_symlink() and ENV.is_file() and ENV.stat().st_uid == 0
            and ENV.stat().st_mode & 0o777 == 0o600, "请检查 daily.env 所有者和权限")
    ca = setup_ca(args.ca_sha256)
    original = ENV.read_bytes()
    with tempfile.NamedTemporaryFile(dir=SITE, prefix=".daily.env.before-once-", delete=False) as saved:
        saved.write(original)
        backup = Path(saved.name)
    print("ENV_BACKUP=" + str(backup), flush=True)
    settings = ["--ca-bundle", str(ca)]
    if args.import_https_proxy and (os.getenv("https_proxy") or os.getenv("HTTPS_PROXY")):
        settings.append("--import-https-proxy")
    call("bash", "deploy/daily/tc02.sh", "settings", *settings)
    updated = ENV.read_bytes()
    try:
        output = call("systemd-run", "--wait", "--quiet", "--pipe", "--property=EnvironmentFile=" + str(ENV),
                      "--property=WorkingDirectory=" + str(ROOT), "--property=UMask=0077",
                      PYTHON, "-I", "-u", str(Path(__file__).resolve()), "_probe", args.environment, args.case,
                      args.verify_day, str(ca), capture=True, timeout=600).decode()
        print(output.rstrip(), flush=True)
        reference = int(re.search(r"(?m)^GITHUB_TIME=(\d+)$", output).group(1))
        local = time.time()
        seconds = delay_seconds(target, reference, local)
        require(ENV.read_bytes() == updated, "预检期间站点配置有变，未启动定时器")
        arm(seconds)
    except BaseException:
        if ENV.read_bytes() == updated:
            backup.replace(ENV)
            print("准备失败，已恢复原有 daily.env", file=sys.stderr)
        raise
    print("NIGHTLY_ONCE=waiting 北京时间", target.isoformat(), "倒计时", seconds, "秒")
    print("按当前主机时钟预计", datetime.fromtimestamp(local + seconds, CHINA).isoformat(timespec="seconds"))
    print("仅本次开机有效，等待期间请勿重启主机或重启定时器。执行结果见 journalctl -u", SERVICE)


def main():
    if sys.argv[1:2] == ["_probe"]:
        check_site(*sys.argv[2:])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--at", required=True, help="北京时间 YYYY-MM-DDTHH:MM")
    parser.add_argument("--verify-day", required=True, help="仅用于探测下载的已发布业务日 YYYYMMDD")
    parser.add_argument("--environment", required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument("--ca-sha256", required=True, type=str.lower)
    parser.add_argument("--import-https-proxy", action="store_true")
    prepare(parser.parse_args())


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit("未完成 " + str(exc))
