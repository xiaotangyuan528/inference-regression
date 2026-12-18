"""Read-only systemd adapter. A manual service run never counts as timer evidence."""
import platform
import re
import subprocess

SERVICE = "kvclient-daily.service"
TIMER = "kvclient-daily.timer"
DRILL = "kvclient-daily-drill.service"


def journal_matches(folder, report, unit=SERVICE):
    invocation = report["host"].get("invocationId", "")
    if not re.fullmatch("[0-9a-f]{32}", invocation):
        return False
    try:
        log = subprocess.check_output(
            ["journalctl", "--no-pager", "-q", "-o", "cat", "_SYSTEMD_UNIT=" + unit,
             "_SYSTEMD_INVOCATION_ID=" + invocation],
            text=True, errors="replace", stderr=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return ("BATCH_REPORT=" + str(folder / "summary.json")) in log.splitlines()


def timer_matches(folder, report, verify=journal_matches):
    host = report["host"]
    trigger = host.get("triggerTimeUs")
    # TriggeredBy= lists possible triggers. Neither it nor a start near 01:00 proves a timer fired.
    return (host.get("triggerUnit") == TIMER and type(trigger) is int
            and 0 < trigger <= report["started"] * 1_000_000
            and verify(folder, report))


def service_context(env):
    """Keep only non-secret systemd activation fields. A service can also be started by hand."""
    context = dict(os=platform.system(), architecture=platform.machine())
    invocation = env.get("INVOCATION_ID", "")
    if re.fullmatch("[0-9a-f]{32}", invocation):
        context["invocationId"] = invocation
        when = env.get("TRIGGER_TIMER_REALTIME_USEC", "")
        if env.get("TRIGGER_UNIT") == TIMER and re.fullmatch("[1-9][0-9]{0,18}", when):
            context.update(triggerUnit=TIMER, triggerTimeUs=int(when))
    return context
