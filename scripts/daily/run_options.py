"""One-run overrides. The normal timer and manual launch use the same site defaults."""
from dataclasses import dataclass, replace
from pathlib import Path
import re

import matrix
import plans


@dataclass(frozen=True)
class Selection:
    cases: tuple = ()
    version: str = ""
    local: str = ""
    manifest: str = ""
    shared: bool = False
    wheel_only: bool = False
    all_cases: bool = False

    @property
    def trial(self):
        return bool(self.cases or self.version or self.local or self.shared or self.all_cases)

    def site_selection(self, env):
        version = env.get("UCM_DAILY_REPLAY_WHEEL", "")
        if not version or self.version or self.local:
            return self
        if self.manifest:
            raise ValueError("--manifest-sha256 必须搭配显式 --version 或 --local")
        pin = env.get("UCM_DAILY_WHEEL_MANIFEST_SHA256", "")
        if not re.fullmatch(r"[0-9a-f]{64}", pin):
            raise ValueError("UCM_DAILY_REPLAY_WHEEL 需要可信的 UCM_DAILY_WHEEL_MANIFEST_SHA256")
        return replace(self, version=version, manifest=pin, wheel_only=True)

    def configure(self, config, raw):
        cfg = plans.load(config, raw, shared=self.shared)
        if self.cases or self.all_cases:
            cfg = dict(cfg, scheduled_cases=list(matrix.enabled_cases(cfg)))
        if self.all_cases:
            if self.cases:
                raise ValueError("--all 与 --case 不能同时使用")
            # Keep the regular order first. Disabled drafts never change the persistent rollout.
            active = cfg["scheduled_cases"]
            cfg = dict(cfg, enabled_cases=active + [name for name in matrix.catalog(cfg) if name not in active])
        if self.cases:
            cases = plans.names(list(self.cases), plans.CASE_ID, "cases")
            if not set(cases) <= set(matrix.catalog(cfg)):
                raise ValueError("用例不在当前套件中，请核对 --case")
            cfg = dict(cfg, enabled_cases=list(cases))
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
        return cfg

    def describe(self):
        if self.local:
            return {"source": "local"}
        if self.version:
            return {"source": "version", "version": self.version}
        return {"source": "latest"}


def arguments(parser, *, allow_all=True):
    parser.add_argument("--shared", action="store_true", help="本轮允许共享已分配的卡，默认沿用站点策略")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--case", action="append", dest="case_ids", metavar="ID", help="本轮用例，可重复指定")
    if allow_all:
        scope.add_argument("--all", action="store_true", dest="all_cases", help="仅预览或预检全部用例，不修改每日清单")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--version", help="指定候选版本，如 0.1.0rc10")
    group.add_argument("--replay-wheel", help="仅复跑指定 Wheel 版本，兼容旧入口")
    group.add_argument("--local", help="已下载的候选清单与包所在目录")
    parser.add_argument("--manifest-sha256", help="本地包或指定版本候选清单的独立可信摘要")


def parse(args):
    for value in (args.version, args.replay_wheel, args.local, args.manifest_sha256):
        if value is not None and not value.strip():
            raise ValueError("候选包选项不能为空")
    return Selection(tuple(args.case_ids or ()), args.version or args.replay_wheel or "",
                     args.local or "", args.manifest_sha256 or "", args.shared, bool(args.replay_wheel),
                     getattr(args, "all_cases", False))
