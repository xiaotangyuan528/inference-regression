"""Compile a trusted list of cache actions into independently auditable instances."""
from collections import Counter
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Action:
    required: bool = False
    report: bool = False
    engine_log: str = ""


ACTIONS = {
    "start": Action(required=True, engine_log="write-engine"),
    "health": Action(),
    "request": Action(report=True),
    "write": Action(required=True, report=True),
    "restart": Action(engine_log="readback-engine"),
    "health_after_restart": Action(),
    "readback": Action(report=True),
    "stop": Action(),
    "verify": Action(report=True),
    "perf_seed": Action(report=True),
    "perf_measure": Action(report=True),
}
PERF_STEPS = {
    "cold": ("start", "perf_measure"),
    "hbm": ("start", "perf_seed", "perf_measure"),
    "external": ("start", "perf_seed", "restart", "perf_measure"),
}
MANDATORY = tuple(key for key, spec in ACTIONS.items() if spec.required)
REPORTS = frozenset(key for key, spec in ACTIONS.items() if spec.report)
# Both existing controllers must have room for download, install and finish.
MAX_STEPS = 13


def ordered(steps):
    """Accept an ordered list or the original one-parent dependency mapping."""
    if isinstance(steps, dict):
        pending = dict(steps)
        steps = []
        while pending:
            parent = steps[-1:] or []
            ready = [step for step, needs in pending.items() if needs == parent]
            if len(ready) != 1:
                raise ValueError("Scenario needs one ordered path without forks, unknown steps or cycles")
            steps.append(ready[0])
            del pending[ready[0]]
    error = "Missing, unsupported or out-of-order cache scenario step"
    if (not isinstance(steps, list) or len(steps) > MAX_STEPS
            or not all(isinstance(s, str) and s in ACTIONS and not s.startswith("perf_") for s in steps)
            or not set(MANDATORY) <= set(steps)):
        raise ValueError(error + f" (at most {MAX_STEPS} actions)")
    active = written = pending_read = read = False
    for i, action in enumerate(steps):
        if action == "start":
            if active:
                raise ValueError(error)
            active, written, read = True, False, False
        elif action == "verify":
            if i != len(steps) - 1 or not written:
                raise ValueError(error)
        elif not active:
            raise ValueError(error)
        elif action == "write":
            # A new write starts a new request prefix. Finish any earlier cycle first.
            if pending_read or (written and not read):
                raise ValueError(error)
            written, read = True, False
        elif action == "restart":
            if not written or pending_read:
                raise ValueError(error)
            pending_read = True
        elif action == "health_after_restart":
            if not pending_read:
                raise ValueError(error)
        elif action == "readback":
            if not written:
                raise ValueError(error)
            pending_read, read = False, True
        elif action == "stop":
            if not written or pending_read:
                raise ValueError(error)
            active = False
    if pending_read or not written:
        raise ValueError(error)
    return steps


def verb(name):
    """Only the compiler may add a sequence number. Unknown strings never become commands."""
    match = re.fullmatch(r"([a-z_]+)_([1-9][0-9]?)", name) if isinstance(name, str) else None
    if match and match[1] in ACTIONS and 2 <= int(match[2]) <= MAX_STEPS:
        return match[1]
    return name


def engine_log(name):
    action = verb(name)
    spec = ACTIONS.get(action)
    return spec.engine_log + name[len(action):] if spec and spec.engine_log else ""


def workflow(steps, *, performance=None):
    if performance is None:
        steps = ordered(steps)
    elif performance not in PERF_STEPS or tuple(steps) != PERF_STEPS[performance]:
        raise ValueError("Invalid performance workflow")
    graph = []
    counts = Counter()
    for action in ["download", "install", *steps]:
        counts[action] += 1
        step = action if counts[action] == 1 else f"{action}_{counts[action]}"
        reports = [step + "/test-report.json"] if action in REPORTS else []
        graph.append(dict(id=step, needs=[graph[-1]["id"]] if graph else [], reports=reports))
    return graph


def combined(spec):
    return spec.get("version") == 2


def combined_workflow(spec):
    """Freeze one engine lifecycle. 'after' waits for completion, 'needs' requires success."""
    functional = spec["functional"]
    targets = spec["scenarios"]
    seconds = spec["timeout_seconds"]
    if (type(functional) is not bool or targets not in (["external"], ["hbm"], ["external", "hbm"])
            or type(seconds) is not int or not 1 <= seconds <= 3600):
        raise ValueError("Invalid combined test plan")
    graph = []

    def add(step, *needs):
        row = dict(id=step, needs=list(needs), after=[graph[-1]["id"]] if graph else [],
                   reports=[step + "/test-report.json"] if verb(step) in REPORTS else [])
        if verb(step) in ("perf_seed", "perf_measure"):
            row["timeoutMs"] = seconds * 1000
        graph.append(row)

    add("download")
    add("install", "download")
    add("start", "install")
    if functional:
        add("write", "start")
    external = "external" in targets
    if external:
        add("perf_seed", "start")
    if functional or external:
        add("restart", "perf_seed" if not functional and len(targets) == 1 else "start")
    if functional:
        add("readback", "write", "restart")
    if external:
        add("perf_measure", "perf_seed", "restart")
    if "hbm" in targets:
        suffix = "_2" if external else ""
        engine = "restart" if functional or external else "start"
        add("perf_seed" + suffix, engine)
        add("perf_measure" + suffix, "perf_seed" + suffix, engine)
    return graph


def action_names(profile):
    if "workflow" not in profile:
        return ("start", "write", "restart", "readback")
    return tuple(step["id"] for step in profile["workflow"])


@dataclass(frozen=True)
class Invocation:
    step: str
    action: str
    engine_log: str
    writer: str


def invocations(profile):
    """Derive the current engine and the exact producing write from the frozen order."""
    names = action_names(profile)
    if "workflow" in profile:
        spec = profile.get("performance", {})
        expected = (combined_workflow(spec) if combined(spec) else
                    workflow([verb(k) for k in names[2:]], performance=spec.get("cache")))
        if profile["workflow"] != expected:
            raise ValueError("Unexpected action ID, dependency or report path")
    log = writer = ""
    for step in names:
        action = verb(step)
        if action not in ACTIONS:
            continue
        if action == "start":
            writer = ""
        if action == "write":
            writer = step
        log = engine_log(step) or log
        yield Invocation(step, action, log, writer)


def invocation(profile, step):
    for entry in invocations(profile):
        if entry.step == step:
            return entry
    raise ValueError("Action absent from frozen plan")


def report_phases(profile):
    return tuple(name for name in action_names(profile) if verb(name) in REPORTS)


def engine_logs(profile):
    return tuple(engine_log(name) for name in action_names(profile) if engine_log(name))
