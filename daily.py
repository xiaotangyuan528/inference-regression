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


def parser():
    cli = argparse.ArgumentParser(description="KV Client 每日看护。无覆盖参数时沿用正式站点。")
    sub = cli.add_subparsers(dest="action", required=True)
    for name, message in (("plan", "离线查看计划"), ("check", "检查环境和候选包"), ("run", "运行用例")):
        cmd = sub.add_parser(name, help=message, allow_abbrev=False)
        run_options.arguments(cmd, allow_all=name != "run")
        if name == "plan":
            cmd.add_argument("--config", type=Path)
    for name in ("status", "logs", "report"):
        cmd = sub.add_parser(name, allow_abbrev=False)
        cmd.add_argument("--batch", help="指定 batch. 开头的批次，默认最近一次实际运行")
        cmd.add_argument("--archive", type=Path, help="直接查看归档目录，不读取站点凭据")
        if name == "report":
            cmd.add_argument("--verify", action="store_true", help="离线核对归档执行结果、摘要和用例快照")
        if name == "logs":
            cmd.add_argument("--case", help="指定用例 ID")
            cmd.add_argument("-f", "--follow", action="store_true")
            cmd.add_argument("-n", "--lines", type=int, default=60)
    return cli


def system_command(action, override):
    # Let systemd load the exact same EnvironmentFile as the scheduled unit, never source it as shell code.
    return ["systemd-run", "--wait", "--pipe", "--quiet", "-p", f"EnvironmentFile={host_paths.ENV_FILE}",
            "-p", f"WorkingDirectory={ROOT}", "-p", "UMask=0077", "/usr/bin/env",
            "UCM_AUTO_BUILD=0", "UCM_RC_PUBLISH=0", "UCM_KEEP_DAYS=", "/usr/bin/python3", "-u",
            str(ROOT / "scripts/daily/nightly.py"), str(host_paths.SITE),
            *(["--" + action] if action in ("check", "plan") else []), *override]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    args = parser().parse_args(argv)
    if args.action in ("status", "report", "logs"):
        if args.archive:
            return batch_view.show(args, args.archive)
        if os.getenv("UCM_DAILY_ARCHIVE") or not host_paths.ENV_FILE.exists():
            return batch_view.show(args, Path(host_paths.output_paths(os.environ)["UCM_DAILY_ARCHIVE"]))
        # No secrets in arguments. Fetch the configured report path in a short-lived service.
        command = ["systemd-run", "--wait", "--pipe", "--quiet", "-p", f"EnvironmentFile={host_paths.ENV_FILE}",
                   "-p", f"WorkingDirectory={ROOT}", "/usr/bin/python3", "-c",
                   "from scripts.daily.host_paths import output_paths; import os; "
                   "print(output_paths(os.environ)['UCM_DAILY_ARCHIVE'])"]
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
        return nightly.preview(config, options=options)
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
