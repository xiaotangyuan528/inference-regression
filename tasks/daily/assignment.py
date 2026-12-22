"""Select one local station. Dispatch never opens a remote connection or mutates a suite."""
from dataclasses import dataclass
import re

CASE_ID = re.compile(r"TC-[0-9]{2,6}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")


def selection(values, catalog=None):
    if (not isinstance(values, list) or not values
            or not all(isinstance(v, str) and CASE_ID.fullmatch(v) for v in values)
            or len(set(values)) != len(values)):
        raise ValueError("Expected distinct, nonempty assigned cases")
    if catalog is not None and not set(values) <= set(catalog):
        raise ValueError("指派的用例不在当前套件中，请核对 " + ", ".join(sorted(set(values) - set(catalog))))
    return tuple(values)


def strategy(mode):
    if mode not in ("dsh", "script"):
        raise ValueError("请检查每日配置的 mode，只允许 script 或 dsh")
    return mode


@dataclass(frozen=True)
class Assignment:
    environment: str
    mode: str
    cases: tuple
    source: str
    station: str = ""

    def describe(self):
        return dict(environment=self.environment, strategy=self.mode, cases=list(self.cases),
                    source=self.source, station=self.station)


def dispatch(site, catalog, default_cases, *, explicit_mode=None):
    """Assignments are authoritative for the local environment or named station only."""
    env = site["environment"]
    if "assignments" not in site:
        if "station" in site:
            raise ValueError("station requires assignments")
        override = "enabled_cases" in site
        return Assignment(env, strategy(site.get("mode", "dsh")),
                          selection(site.get("enabled_cases", default_cases), catalog),
                          "site" if override else "suite")
    entries = site["assignments"]
    if "enabled_cases" in site or not isinstance(entries, list) or not entries:
        raise ValueError("Use one nonempty assignments list or enabled_cases")
    selected = None
    seen = set()
    station = site.get("station", "")
    if "station" in site and (not isinstance(station, str) or not NAME.fullmatch(station)):
        raise ValueError("Invalid station")
    for entry in entries:
        fields = {"environment", "cases", "strategy"}
        if (not isinstance(entry, dict) or set(entry) not in (fields, fields | {"station"})
                or not all(isinstance(entry[k], str) and NAME.fullmatch(entry[k])
                           for k in ("environment", "station") if k in entry)):
            raise ValueError("Invalid assignment fields")
        target = entry.get("station", "")
        key = ("station", target) if target else ("environment", entry["environment"])
        if key in seen:
            raise ValueError("Duplicate assignment for " + key[1])
        seen.add(key)
        cases = selection(entry["cases"])
        mode = strategy(entry["strategy"])
        if station == target and entry["environment"] == env:
            if explicit_mode is not None and explicit_mode != mode:
                raise ValueError("站点 mode 与指派 strategy 冲突，请只保留指派策略")
            selected = Assignment(env, mode, selection(list(cases), catalog), "assignments", target)
    if not selected:
        raise ValueError(f"未找到本机任务指派，核对 environment={env} 和 station={station}")
    return selected
