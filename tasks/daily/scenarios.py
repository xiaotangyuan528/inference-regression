"""Compile reviewed cache actions to a linear dependency chain, without running YAML as code."""

# A named task can be reused by multiple scenarios. Each instance has one handoff slot.
# Require a write before an optional read. "readback" always means an external read.
DEPENDENCIES = {
    "start": (),
    "health": ("start",),
    "write": ("start",),
    "restart": ("write",),
    "health_after_restart": ("restart",),
    "readback": ("write",),
    "verify": ("write",),
}
REPORTS = {"write", "readback", "verify"}
MANDATORY = ("start", "write")


def ordered(steps):
    """Accept a list in execution order or an explicit one-parent dependency mapping."""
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
    if (not isinstance(steps, list) or not all(isinstance(s, str) for s in steps)
            or steps != [s for s in DEPENDENCIES if s in steps]
            or not set(MANDATORY) <= set(steps)
            or any(not set(DEPENDENCIES[s]) <= set(steps) for s in steps)
            or ("restart" in steps and "readback" not in steps)):
        raise ValueError("Missing, unsupported or out-of-order cache scenario step")
    return steps


def workflow(steps):
    graph = []
    for action in ["download", "install", *ordered(steps)]:
        reports = [action + "/test-report.json"] if action in REPORTS else []
        graph.append(dict(id=action, needs=[graph[-1]["id"]] if graph else [], reports=reports))
    return graph


def action_names(profile):
    if "workflow" not in profile:
        return ("start", "write", "restart", "readback")
    return tuple(step["id"] for step in profile["workflow"])


def report_phases(profile):
    return tuple(name for name in action_names(profile) if name in REPORTS)


def engine_logs(profile):
    names = action_names(profile)
    return ("write-engine", "readback-engine") if "restart" in names else ("write-engine",)
