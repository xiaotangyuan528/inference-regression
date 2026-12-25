"""Build a commit-pinned Wheel or Mooncake trial from the existing offline framework."""
import argparse
import json
from pathlib import Path
import tempfile
from zipfile import ZipFile, ZipInfo

from package_tc02 import ROOT, PARSER_SHA, git, plans, sha
import trial_mooncake


def build(name, environment, parser, output, *, batch=None):
    branch = git("branch", "--show-current").decode().strip()
    rev = git("rev-parse", "HEAD").decode().strip()
    if not branch or git("status", "--porcelain") or git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("需要干净的完整 Git 分支")
    cfg = plans.site_config(dict(version=2, mode="script", environment=environment))
    if batch is not None:
        if name is not None or not batch.is_relative_to(ROOT) or batch.parent != ROOT / "config/trials":
            raise ValueError("只允许随仓库交付的独立批次配置")
        assigned = plans.load(batch)
        if (assigned.get("environment") != environment or assigned["mode"] != "script"
                or assigned["defaults"].get("exclusive", True) or not assigned.get("enabled_cases")):
            raise ValueError("独立批次需要对应的 Script 共享站点及明确指派")
        for member in assigned["enabled_cases"]:
            row = assigned["cases"][member]
            if row["image"] not in assigned["images"]:
                raise ValueError("独立批次缺少固定镜像 " + member)
            if plans.ARTIFACT[row["profile"]["connector"]] == "mooncake":
                trial_mooncake.candidate(assigned)
    elif name is not None:
        profile = cfg["cases"][name]["profile"]
        if "base_image" not in profile or profile.get("image_recipe"):
            raise ValueError("目标用例没有固定的原生基础镜像")
        if plans.ARTIFACT[profile["connector"]] == "mooncake":
            trial_mooncake.candidate(cfg)
    if sha(parser) != PARSER_SHA:
        raise ValueError("PyYAML 摘要不符")
    parent = plans.read(ROOT / "config/install-defaults.json")[environment]["work_root"]
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "framework.bundle"
        ref = "refs/heads/" + branch
        git("-c", "pack.threads=1", "bundle", "create", "--version=2", str(bundle), ref, "HEAD")
        git("bundle", "verify", str(bundle))
        if set(git("bundle", "list-heads", str(bundle)).decode().splitlines()) != {rev + " HEAD", rev + " " + ref}:
            raise ValueError("Git 版本已变化")
        pins = dict(case=name, environment=environment, parent=parent, branch=branch, commit=rev,
                    prefix=(name or "models").lower().replace("-", "") + "-" + environment,
                    files={"framework.bundle": sha(bundle), "pyyaml.zip": PARSER_SHA})
        if batch is not None:
            pins.update(batch=batch.relative_to(ROOT).as_posix(), prefix="batch-" + environment)
        with ZipFile(output, "x") as kit:
            kit.writestr(ZipInfo("workspace.py"), git("show", rev + ":scripts/daily/workspace.py"))
            kit.writestr(ZipInfo("__main__.py"), git("show", rev + ":deploy/daily/wheel_trial.py"))
            kit.writestr(ZipInfo("trial.json"), json.dumps(pins, sort_keys=True))
            kit.writestr(ZipInfo("framework.bundle"), bundle.read_bytes())
            kit.writestr(ZipInfo("pyyaml.zip"), parser.read_bytes())
    print(sha(output) + "  " + output.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--case")
    scope.add_argument("--batch", type=Path, help="封装 config/trials/ 中的独立批次")
    scope.add_argument("--models-only", action="store_true", help="只核对套件权重，不提供执行用例的入口")
    parser.add_argument("--environment", required=True)
    parser.add_argument("--pyyaml", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build(args.case, args.environment, args.pyyaml, args.output, batch=args.batch.resolve() if args.batch else None)
