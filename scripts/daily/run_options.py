"""One-run overrides. The normal timer and manual launch use the same site defaults."""
from dataclasses import dataclass, replace
from pathlib import Path
import re

import matrix
import nightly_wheel
import plans
import perf_plan


def group_cases(cfg, group):
    """Resolve an explicit suite/group without evaluating other trial groups."""
    suite, separator, name = group.partition("/")
    if (not separator or not plans.NAME.fullmatch(suite) or not plans.NAME.fullmatch(name)
            or suite not in cfg.get("suites", [])):
        raise ValueError("--group 需要已配置的套件和分组，如 kvclient/ucm")
    root = Path(cfg["test_root"])
    path = plans.beneath(root, suite, "groups.yaml")
    if not path.is_file():
        raise ValueError(f"{suite} 缺少 groups.yaml")
    mapping = plans.read(path)
    if name not in mapping:
        raise ValueError(f"{suite}/groups.yaml 未定义分组 {name}")
    members = plans.names(mapping[name], plans.CASE_ID, group)
    if any(cfg["catalog"].get(member) != suite for member in members):
        raise ValueError(f"{group} 包含不在该套件中的用例")
    return members


@dataclass(frozen=True)
class Selection:
    cases: tuple = ()
    version: str = ""
    local: str = ""
    manifest: str = ""
    shared: bool = False
    wheel_only: bool = False
    all_cases: bool = False
    group: str = ""
    perf: str = ""
    workload: str = ""
    trial_site: bool = False

    @property
    def trial(self):
        return bool(self.trial_site or self.cases or self.version or self.local or self.shared or self.all_cases or self.group or self.perf)

    def validate_performance(self):
        if self.perf and (len(self.cases) != 1 or self.all_cases or self.group):
            raise ValueError("--perf 必须用 --case 指定一组用例")
        if self.workload and not self.perf:
            raise ValueError("--workload 仅用于 --perf")

    def site_selection(self, env):
        version = env.get("UCM_DAILY_REPLAY_WHEEL", "")
        if version and not (self.version or self.local) and nightly_wheel.enabled(env):
            raise ValueError("Nightly 与站点固定 Wheel 冲突，请执行 tc02.sh settings --nightly")
        if not version or self.version or self.local:
            return self
        if self.manifest:
            raise ValueError("--manifest-sha256 必须搭配显式 --version 或 --local")
        pin = env.get("UCM_DAILY_WHEEL_MANIFEST_SHA256", "")
        if not re.fullmatch(r"[0-9a-f]{64}", pin):
            raise ValueError("UCM_DAILY_REPLAY_WHEEL 需要可信的 UCM_DAILY_WHEEL_MANIFEST_SHA256")
        return replace(self, version=version, manifest=pin, wheel_only=True)

    def configure(self, config, raw, *, tolerant=False):
        self.validate_performance()
        cfg = plans.load(config, raw, shared=self.shared, tolerant=tolerant,
                         perf_case=self.cases[0] if self.perf else None)
        if self.group and (self.cases or self.all_cases):
            raise ValueError("--group 不能与 --case、--all 同用")
        if self.cases or self.all_cases or self.group:
            cfg = dict(cfg, scheduled_cases=list(matrix.enabled_cases(cfg)))
        if self.all_cases:
            if self.cases:
                raise ValueError("--all 与 --case 不能同时使用")
            # Keep the regular order first. Disabled drafts never change the persistent rollout.
            active = cfg["scheduled_cases"]
            cfg = dict(cfg, enabled_cases=active + [name for name in matrix.catalog(cfg) if name not in active])
        if self.group:
            cfg = dict(cfg, enabled_cases=group_cases(cfg, self.group))
        if self.cases:
            cases = plans.names(list(self.cases), plans.CASE_ID, "cases")
            if not set(cases) <= set(matrix.catalog(cfg)):
                if not tolerant or cfg.get("version") != 2:
                    raise ValueError("用例不在当前套件中，请核对 --case")
                for name in cases:
                    if name not in cfg["catalog"]:
                        cfg["catalog"][name] = None
                        cfg["errors"][name] = "用例不在当前套件中，请核对 --case"
            cfg = dict(cfg, enabled_cases=list(cases))
        if cfg.get("disabledTests"):
            cfg["enabled_cases"] = [n for n in cfg["enabled_cases"] if n not in cfg["disabledTests"]]
            if not cfg["enabled_cases"]:
                raise ValueError("选中的用例已关闭全部测试")
        if self.local and self.version:
            raise ValueError("本地包与指定版本不能同时选择")
        if self.manifest and (not (self.local or self.version) or not re.fullmatch("[0-9a-f]{64}", self.manifest)):
            raise ValueError("--manifest-sha256 仅适用于本地包或指定版本，需要 64 位小写十六进制摘要")
        if self.local and not Path(self.local).is_absolute():
            raise ValueError("--local 需要本机候选包目录的绝对路径")
        if self.version and not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+rc[0-9]+", self.version):
            raise ValueError("指定版本格式应为 0.1.0rc9")
        if self.version or self.local:
            kinds = {matrix.artifact(name, cfg["cases"][name]) for name in matrix.enabled_cases(cfg)
                     if name in cfg["cases"]}
            if len(kinds) != 1 or (self.wheel_only and kinds != {"wheel"}):
                raise ValueError("指定版本或本地包仅适用于一种制品，请用 --case 选择对应的用例")
        if self.perf:
            cfg["performance"] = perf_plan.configure(cfg, self.cases[0], self.perf, self.workload or "smoke")
        return cfg

    def describe(self):
        if self.local:
            return {"source": "local"}
        if self.version:
            return {"source": "version", "version": self.version}
        return {"source": "latest"}


def arguments(parser, *, allow_all=True):
    parser.add_argument("--perf", choices=tuple(perf_plan.PERF_STEPS), help="独立 AISBench 性能试跑，需指定一组 --case")
    parser.add_argument("--workload", help="testcases/common/performance 下的工作负载名，默认 smoke")
    parser.add_argument("--shared", action="store_true", help="本轮允许共享已分配的卡，默认沿用站点策略")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--case", action="append", dest="case_ids", metavar="ID", help="本轮用例，可重复指定")
    scope.add_argument("--group", help="临时选择套件下的分组，如 kvclient/ucm-next")
    if allow_all:
        scope.add_argument("--all", action="store_true", dest="all_cases", help="仅预览或预检全部用例，不修改每日清单")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--version", help="指定候选版本，如 0.1.0rc10")
    group.add_argument("--replay-wheel", help="仅复跑指定 Wheel 版本，兼容旧入口")
    group.add_argument("--local", help="已下载的候选清单与包所在目录")
    parser.add_argument("--manifest-sha256", help="本地包或指定版本候选清单的独立可信摘要")


def parse(args):
    group = getattr(args, "group", None)
    if group is not None and not group.strip():
        raise ValueError("--group 不能为空")
    if getattr(args, "workload", None) is not None and not args.workload.strip():
        raise ValueError("--workload 不能为空")
    for value in (args.version, args.replay_wheel, args.local, args.manifest_sha256):
        if value is not None and not value.strip():
            raise ValueError("候选包选项不能为空")
    result = Selection(tuple(args.case_ids or ()), args.version or args.replay_wheel or "",
                     args.local or "", args.manifest_sha256 or "", args.shared, bool(args.replay_wheel),
                     getattr(args, "all_cases", False), group or "", getattr(args, "perf", None) or "",
                     getattr(args, "workload", None) or "")
    result.validate_performance()
    return result
