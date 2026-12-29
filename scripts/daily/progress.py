"""Read-only host progress for both workflow controllers. Never relay raw task output."""
if __package__:
    from . import workspace
else:
    import workspace

from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import threading
import time

from evidence import valid_session_name

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
from engine_health import MESSAGES, bounded_text, diagnose, failure_code, log_stats

from scenarios import engine_log, verb
LABELS = {"download": "校验候选包", "source": "拉取源码", "build": "构建", "install": "安装",
          "perf_seed": "预埋独立前缀", "perf_measure": "AISBench 正式测量",
          "start": "首次启动", "write": "缓存写入", "restart": "引擎重启", "readback": "缓存回读",
          "request": "独立推理请求", "stop": "停止引擎", "health": "健康检查", "health_after_restart": "重启后健康检查", "verify": "结果校验"}


def object_at(path):
    try:
        data = json.loads(bounded_text(path))
        return data if isinstance(data, dict) else {}
    except (ValueError, RecursionError):
        return {}


def identify(index, mode):
    """Ignore unfinished, malformed or unrelated session indexes even on interrupted starts."""
    if not workspace.safe(index):
        return None
    raw = bounded_text(index).strip()
    folder = Path(raw)
    if (not workspace.owns(index, folder)
            or not valid_session_name(folder.name, mode) or folder.is_symlink()
            or bounded_text(folder / "mode").strip() != mode):
        return None
    run = bounded_text(folder / "run-id").strip()
    if not re.fullmatch("[a-f0-9-]{36}", run) or (folder / run).is_symlink():
        return None
    return folder / run


def duration(step, end=None):
    def stamp(text):
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    try:
        stop = stamp(step["endedAt"]) if end is None else end
        return round(max(0, stop - stamp(step["startedAt"])), 3)
    except (AttributeError, KeyError, ValueError, OverflowError, OSError, TypeError):
        return None


def details(run, phase, steps):
    """Derive timings even on failed cases. Downstream evidence checks remain independent."""
    timings = {}
    if isinstance(steps, dict):
        for key, step in steps.items():
            if verb(key) in LABELS and isinstance(step, dict) and step.get("state") != "skipped":
                value = duration(step)
                if value is not None:
                    timings[key] = value
    result = {"stepDurationsSeconds": timings}
    if not isinstance(phase, str) or not engine_log(phase) or run.is_symlink() or (run / "output").is_symlink():
        return result
    log = run / "output" / (engine_log(phase) + ".log")
    text = bounded_text(log, tail=True)
    recorded = object_at(log.with_suffix(".failure.json"))
    code = recorded.get("code")
    if not isinstance(code, str) or code not in MESSAGES:
        code = None
    if code in (None, "worker-died", "engine-core", "engine-exited", "readiness-timeout"):
        code = diagnose(log, failure_code(text) or code)
    if code:
        stats = log_stats(text)
        kv = recorded.get("kvAvailableGiB")
        if type(kv) in (float, int) and -1e6 <= kv <= 1e6:
            stats["kvAvailableGiB"] = kv
        reason = MESSAGES[code]
        if "kvAvailableGiB" in stats:
            reason += f"，可用 KV 缓存 {stats['kvAvailableGiB']:.2f} GiB"
        result["failure"] = dict(code=code, message=reason, log="output/" + log.name, **stats)
    return result


def snapshot(index, mode, elapsed):
    run = identify(index, mode)
    if not run:
        return "docker", f"准备 Docker，已用 {elapsed}s"
    steps = object_at(run / "state.json").get("steps")
    current = next(((name, step) for name, step in steps.items() if verb(name) in LABELS
                    and isinstance(step, dict) and step.get("state") == "running"), None
                   ) if isinstance(steps, dict) else None
    if not current:
        return "controller", f"等待编排或清理，用例已用 {elapsed}s"
    name, step = current
    seconds = duration(step, time.time())
    detail = f"{name} {LABELS[verb(name)]}，" + (f"已用 {int(seconds)}s" if seconds is not None else f"用例已用 {elapsed}s")
    if engine_log(name) and not (run / "output").is_symlink():
        log = run / "output" / (engine_log(name) + ".log")
        stats = log_stats(bounded_text(log, tail=True))
        if "shardsTotal" in stats:
            detail += f"，已加载权重分片 {stats['shardsLoaded']}/{stats['shardsTotal']}"
        if "kvAvailableGiB" in stats:
            detail += f"，可用 KV 缓存 {stats['kvAvailableGiB']:.2f} GiB"
        detail += f"，日志 {log}"
    return name, detail


@contextmanager
def monitor(name, index, mode, *, interval=60, poll=2):
    """An observation failure must not change the workflow result or stop the runner."""
    stopped = threading.Event()

    def watch():
        previous, last = None, 0
        start = time.monotonic()
        while not stopped.wait(poll):
            now = time.monotonic()
            try:
                phase, line = snapshot(index, mode, int(now - start))
                if phase != previous or now - last >= interval:
                    print(f"[{name}] {line}", flush=True)
                    previous, last = phase, now
            except (OSError, ValueError, TypeError, RuntimeError):
                continue

    thread = threading.Thread(target=watch, daemon=True, name="daily-progress")
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join(timeout=1)
