"""Compile reviewed cache actions to a linear dependency chain, without running YAML as code."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Action:
    needs: tuple = ()
    required: bool = False
    report: bool = False
    paired: str = ""
    engine_log: str = ""


# Order, prerequisites, evidence slots and engine launches are part of one trusted action catalog.
ACTIONS = {
    "start": Action(required=True, engine_log="write-engine"),
    "health": Action(("start",)),
    "write": Action(("start",), required=True, report=True),
    "restart": Action(("write",), paired="readback", engine_log="readback-engine"),
    "health_after_restart": Action(("restart",)),
    "readback": Action(("write",), report=True),
    "verify": Action(("write",), report=True),
}
MANDATORY = tuple(key for key, spec in ACTIONS.items() if spec.required)
REPORTS = frozenset(key for key, spec in ACTIONS.items() if spec.report)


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
            or steps != [s for s in ACTIONS if s in steps]
            or not set(MANDATORY) <= set(steps)
            or any(not set(ACTIONS[s].needs) <= set(steps) for s in steps)
            or any(ACTIONS[s].paired and ACTIONS[s].paired not in steps for s in steps)):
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
    return tuple(ACTIONS[name].engine_log for name in action_names(profile)
                 if name in ACTIONS and ACTIONS[name].engine_log)
