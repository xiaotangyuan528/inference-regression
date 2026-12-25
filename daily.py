#!/usr/bin/env python3
"""Single host entry for the Ascend Docker daily service, one-off trials and local reports."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts/daily"))
import host_paths
import run_options
import batch_view
import wheel_catalog
import public_downloads


def parser():
    cli = argparse.ArgumentParser(description="KV Client 每日看护。无覆盖参数时沿用正式站点。")
    sub = cli.add_subparsers(dest="action", required=True)
    for name, message in (("plan", "离线查看计划"), ("check", "检查环境和候选包"), ("run", "运行用例")):
        cmd = sub.add_parser(name, help=message, allow_abbrev=False)
        run_options.arguments(cmd, allow_all=name != "run")
        if name == "plan":
            cmd.add_argument("--config", type=Path)
    replay = sub.add_parser("replay", help="用部署包中已核对清单的 Wheel 单次联调", allow_abbrev=False)
    replay.add_argument("version", help="完整候选版本号")
    chosen = replay.add_mutually_exclusive_group()
    chosen.add_argument("--case", action="append", dest="case_ids", metavar="ID")
    chosen.add_argument("--group", help="指定一个 Wheel 分组")
    replay.add_argument("--check", action="store_true", help="仅预检")
    sub.add_parser("drill", help="本机故障演练，不启动推理或发送通知")
    for name in ("status", "logs", "report"):
        cmd = sub.add_parser(name, allow_abbrev=False)
        cmd.add_argument("--batch", help="指定 batch. 开头的批次，默认最近一次实际运行")
        cmd.add_argument("--archive", type=Path, help="直接查看归档目录，不读取站点凭据")
        if name == "report":
            cmd.add_argument("--service", action="store_true", help="另核对本机服务日志、定时触发与故障恢复")
            cmd.add_argument("--verify", action="store_true", help="离线核对归档执行结果、摘要和用例快照")
        if name == "logs":
            cmd.add_argument("--case", help="指定用例 ID")
            cmd.add_argument("-f", "--follow", action="store_true")
            cmd.add_argument("-n", "--lines", type=int, default=60)
    return cli


def system_command(action, override, *, settings=()):
    # Let systemd load the exact same EnvironmentFile as the scheduled unit, never source it as shell code.
    return ["systemd-run", "--wait", "--pipe", "--quiet", "-p", f"EnvironmentFile={host_paths.ENV_FILE}",
            "-p", f"WorkingDirectory={ROOT}", "-p", "UMask=0077", "/usr/bin/env",
            "UCM_AUTO_BUILD=0", "UCM_RC_PUBLISH=0", "UCM_KEEP_DAYS=", *settings, "/usr/bin/python3", "-u",
            str(ROOT / "scripts/daily/nightly.py"), str(host_paths.SITE),
            *(["--" + action] if action in ("check", "plan") else []), *override]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    args = parser().parse_args(argv)
    if args.action == "drill":
        return subprocess.run(["bash", str(ROOT / "deploy/daily/tc02.sh"), "drill-local"], cwd=ROOT).returncode
    if args.action == "replay":
        digest = wheel_catalog.pin(args.version)
        scope = [arg for name in (args.case_ids or []) for arg in ("--case", name)]
        if args.group is not None:
            scope = ["--group", args.group]
        params = ["--replay-wheel", args.version, "--manifest-sha256", digest, *scope]
        # Override the site replay pin for this invocation only. Keep the site's TLS policy.
        settings = ["UCM_NOTIFY_WHEN=off", public_downloads.PINS["wheel"] + "=" + digest]
        command = system_command("check" if args.check else "run", params, settings=settings)
        return subprocess.run(command, cwd=ROOT).returncode
    if args.action == "report" and args.service and (args.archive or not args.verify):
        raise ValueError("--service 只与本站的 report --verify 一起使用")
    if args.action in ("status", "report", "logs"):
        if args.archive:
            return batch_view.show(args, args.archive)
        if os.getenv("UCM_DAILY_ARCHIVE") or not host_paths.ENV_FILE.exists():
            return batch_view.show(args, host_paths.report_location(os.environ, host_paths.SITE))
        # No secrets in arguments. Fetch the configured report path in a short-lived service.
        command = ["systemd-run", "--wait", "--pipe", "--quiet", "-p", f"EnvironmentFile={host_paths.ENV_FILE}",
                   "-p", f"WorkingDirectory={ROOT}", "/usr/bin/python3", "-c",
                   "from scripts.daily.host_paths import report_location,SITE; import os; "
                   "print(report_location(os.environ, SITE))"]
        archive = subprocess.check_output(command, text=True, timeout=20).strip()
        if not Path(archive).is_absolute():
            raise ValueError("无法读取站点报告目录，请用 --archive 指定")
        return batch_view.show(args, Path(archive))
    options = run_options.parse(args)
    if args.action == "plan":
        if args.config is None and host_paths.SITE.is_file() and host_paths.ENV_FILE.is_file():
            # Report the installed version and policy without parsing the private site file in the CLI.
            return subprocess.run(system_command("plan", argv[1:]), cwd=ROOT).returncode
        import nightly
        config = args.config or (host_paths.SITE if host_paths.SITE.is_file() else ROOT / "config/a2-site.json")
        return nightly.preview(config, options=options, env=os.environ)
    if not options.trial and not options.manifest:
        command = ["bash", str(ROOT / "deploy/daily/tc02.sh"), "manual" if args.action == "run" else "check"]
    else:
        command = system_command(args.action, argv[1:])
    return subprocess.run(command, cwd=ROOT).returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        sys.exit(f"操作未完成，{error}")
