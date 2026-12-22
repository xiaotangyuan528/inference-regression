"""Bind one case to one site and resource sample. No controller or Docker side effects."""
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re

import matrix
import artifact_sources
import connector_adapters
import images
import npu_policy
import plans
import runtime_limits
import trial_budget


def absolute(value):
    return PurePosixPath(value).is_absolute() or Path(value).is_absolute()


def expand_case(cfg, name, *, diagnose=False):
    spec = deepcopy(cfg["cases"][name])
    if not isinstance(spec, dict):
        raise ValueError("Expected a case mapping")
    row = {**cfg["defaults"], **spec, "mode": plans.execution_mode(cfg)}
    if cfg.get("version") != 2:
        row["profile"] = npu_policy.bind(plans.definition(name), row)
        row.setdefault("variant", row["profile"].get("variant", "default"))
        row["profile"]["variant"] = row["variant"]
    alias = row["image_alias"] = row["image"]
    row["legacy"] = cfg.get("version") != 2
    try:
        row["image"], row["image_source"] = images.pinned_spec(cfg["images"][alias])
    except (KeyError, ValueError, TypeError):
        reason = f"images.{alias} 需要固定成品镜像完整 ID（sha256: 加 64 位十六进制）"
        if not diagnose:
            raise ValueError(reason) from None
        # Let a diagnostic run report missing model files and hardware in the same pass.
        row["image_error"] = reason
    row.update(runtime_limits.resolve(row))
    for key in ("min_free_hbm_mb", "min_disk_gib"):
        if type(row[key]) is not int or row[key] <= 0:
            field = "resources" if not row["legacy"] else "defaults"
            raise ValueError(f"{name} 请核对 {field}.{key}，需填写正整数")
    if (not absolute(row["model"]) or not isinstance(row["devices"], str)
            or not re.fullmatch("[0-9]+(,[0-9]+)*", row["devices"])):
        raise ValueError(f"{name} 请核对模型绝对路径及物理卡编号（resources.devices）")
    service = connector_adapters.for_case(row["profile"]).master
    if service and not absolute(row[service]):
        raise ValueError("请在 mooncake 指定 Mooncake 配置文件的绝对路径")
    if not isinstance(row.get("variant", "default"), str):
        raise ValueError("Invalid model variant")
    return row


@dataclass(frozen=True)
class ExecutionInstance:
    name: str
    environment: str
    artifact: str
    row: dict

    @classmethod
    def assemble(cls, cfg, name, config, env, *, diagnose=False):
        row = expand_case(cfg, name, diagnose=diagnose)
        row["site"] = str(config)
        kind = matrix.artifact(name, row)
        artifact_sources.spec(kind)
        return cls(name, cfg.get("environment", "legacy"), kind, trial_budget.allocate(row, env))

    def freeze(self, folder, cfg, result):
        """Persist only execution metadata and the case inputs, never the host environment."""
        plans.stage(folder / "plans" / self.name, cfg, self.name, self.row["profile"])
        if "shared_hbm" in self.row:
            result.setdefault("sharedHbm", {})[self.name] = self.row["shared_hbm"]
        result["artifacts"][self.name] = self.artifact
        result.setdefault("instances", {})[self.name] = dict(
            id=f"{folder.name}/{self.name}", strategy=self.row["mode"], environment=self.environment,
            artifact=self.artifact, devices=self.row["devices"], minFreeHBMmb=self.row["min_free_hbm_mb"],
            planSha256=plans.digest(self.row["profile"]))
