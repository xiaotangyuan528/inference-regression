"""Bind one case to one site and resource sample. No controller or Docker side effects."""
import workspace
from batch_record import save
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re

import matrix
import artifact_sources
import connector_adapters
import images
import input_policy
import npu_policy
import plans
import runtime_limits
import trial_budget


def absolute(value):
    return PurePosixPath(value).is_absolute() or Path(value).is_absolute()


def expand_case(cfg, name, *, diagnose=False, master_policy=None):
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
    if service and master_policy == "managed":
        row["master_policy"] = master_policy
    if service and master_policy != "managed" and not absolute(row[service]):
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
    def assemble(cls, cfg, name, config, env, *, diagnose=False, policy=None):
        kind = matrix.artifact(name, cfg["cases"][name])
        policy = policy or input_policy.resolve(kind, cfg, env)
        row = expand_case(cfg, name, diagnose=diagnose, master_policy=policy.get("master"))
        row["site"] = str(config)
        artifact_sources.spec(kind)
        allocation = trial_budget.allocate(row, env)
        if "shared_hbm" in allocation:
            allocation["budget_base"] = row
        return cls(name, cfg.get("environment", "legacy"), kind, allocation)

    def freeze(self, folder, cfg, result):
        """Persist only execution metadata and the case inputs, never the host environment."""
        workspace.ensure(folder / "plans")
        plans.stage(folder / "plans" / self.name, cfg, self.name, self.row["profile"])
        if "shared_hbm" in self.row:
            result.setdefault("sharedHbm", {})[self.name] = self.row["shared_hbm"]
        result["artifacts"][self.name] = self.artifact
        result.setdefault("instances", {})[self.name] = dict(
            id=f"{workspace.batch_id(folder)}/{self.name}", strategy=self.row["mode"], environment=self.environment,
            artifact=self.artifact, devices=self.row["devices"], minFreeHBMmb=self.row["min_free_hbm_mb"],
            planSha256=plans.digest(self.row["profile"]))



def refresh(folder, name, row, env, result):
    """Rebind from the original ceiling, never compound an earlier utilization deduction."""
    if "budget_base" not in row:
        return
    instance = result["instances"][name]
    plans.verify_snapshot(folder, name, instance["planSha256"])
    current = trial_budget.allocate(row["budget_base"], env)
    if "shared_hbm" not in current:
        raise ValueError("Missing launch-time shared HBM sample")
    row.update(current)
    plan = folder / "plans" / name / "case.json"
    save(plan, row["profile"])
    digest = plans.digest(row["profile"])
    plans.verify_snapshot(folder, name, digest)
    instance.update(planSha256=digest, minFreeHBMmb=row["min_free_hbm_mb"])
    result["sharedHbm"][name] = row["shared_hbm"]
