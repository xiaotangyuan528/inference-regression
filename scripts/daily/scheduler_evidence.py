"""Read-only systemd adapter. A manual service run never counts as timer evidence."""
import math
import platform
import re
import subprocess

import notification_channels as channels
import workspace

SERVICE = "kvclient-daily.service"
TIMER = "kvclient-daily.timer"
DRILL = "kvclient-daily-drill.service"


def final_line(report):
    return (f"DAILY_STATUS={report['status']} NOTIFICATION={report['notification']['state']} "
            f"SERVICE_EXIT={report['serviceExitCode']}")


def delivery_succeeded(report):
    delivery = report.get("notification")
    if any(type(report.get(key)) is not int or report[key] != 0 for key in ("exitCode", "serviceExitCode")):
        return False
    finished, delivered = report.get("finished"), report.get("deliveryFinished")
    if not (isinstance(delivery, dict) and type(finished) in (int, float)
            and type(delivered) in (int, float) and 0 < finished <= delivered < math.inf):
        return False
    policy = delivery.get("policy")
    if policy == "always":
        channel = channels.CHANNELS.get(report.get("notificationChannel", channels.DEFAULT))
        return channel is not None and delivery.get("state") == channel.delivered
    return (policy, delivery.get("state")) in (("off", "disabled"), ("failure", "not-required"))


def journal_matches(folder, report, unit=SERVICE):
    invocation = report["host"].get("invocationId", "")
    if (not isinstance(invocation, str) or not re.fullmatch("[0-9a-f]{32}", invocation)
            or type(report.get("exitCode")) is not int or type(report.get("serviceExitCode")) is not int
            or not isinstance(report.get("notification"), dict) or not report["notification"].get("state")
            or not report.get("status")):
        return False
    try:
        log = subprocess.check_output(
            ["journalctl", "--no-pager", "-q", "-o", "cat", "_SYSTEMD_UNIT=" + unit,
             "_SYSTEMD_INVOCATION_ID=" + invocation],
            text=True, errors="replace", stderr=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    markers = [line for line in log.splitlines() if line.startswith(("BATCH_REPORT=", "DAILY_STATUS="))]
    return markers == ["BATCH_REPORT=" + str(folder / "summary.json"), final_line(report)]


def timer_matches(folder, report, verify=journal_matches):
    return workspace.fresh_timer(report["host"], report["started"]) and verify(folder, report)


def service_context(env):
    """Keep only non-secret systemd activation fields. A service can also be started by hand."""
    context = dict(os=platform.system(), architecture=platform.machine())
    invocation = env.get("INVOCATION_ID", "")
    if re.fullmatch("[0-9a-f]{32}", invocation):
        context["invocationId"] = invocation
        when = env.get("TRIGGER_TIMER_REALTIME_USEC", "")
        if env.get("TRIGGER_UNIT") == TIMER:
            context["triggerUnit"] = TIMER
            if re.fullmatch("[1-9][0-9]{0,18}", when):
                context["triggerTimeUs"] = int(when)
    return context
