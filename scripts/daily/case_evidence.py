"""Audit a completed case against the frozen plan, independent of notification and release policy."""
import json
from pathlib import Path
import re

from matrix import plans
import npu_policy
import checkpoints
from engine_adapters import required_flags
from scenarios import engine_logs
import releases
from report_checks import verify_assertions
from evidence import document, valid_session_name, workflow_evidence


def verify_run(run, name, profile, mode):
    history = workflow_evidence(run, profile["workflow"], mode)
    verify_assertions(run / "output", name, profile)
    return history


def verify_engine_args(run, profile):
    """Check actual first-start and restart arguments, including the quantized TP layout."""
    checks = []
    memory = npu_policy.arguments(profile)
    if memory:
        checks.append((memory, "显存"))
    checks.extend(required_flags(profile))
    if not checks:
        return
    for phase in engine_logs(profile):
        args = json.loads((run / "output" / (phase + "-argv.json")).read_text())
        if not isinstance(args, list) or not all(isinstance(x, str) for x in args):
            raise ValueError(f"{phase} 启动参数无效")
        if (profile.get("expert_parallel") is False
                and any(arg.split("=", 1)[0] in ("--enable-expert-parallel", "-ep") for arg in args)):
            raise ValueError(f"{phase} 专家并行与站点配置不符")
        for expected, label in checks:
            flag = expected[0]
            if (args.count(flag) != 1 or any(x.startswith(flag + "=") for x in args)
                    or args[args.index(flag):args.index(flag) + len(expected)] != expected):
                raise ValueError(f"{phase} {label}参数与站点配置不符")


def verify_case(folder, name, row, candidate, *, kind, mode):
    """Re-read the trusted host's session index, assertions and actual package before approval."""
    if (row["status"] != "passed" or row["phase"] != "passed"
            or row["exitCode"] != 0 or row["processExit"] != 0):
        raise ValueError("Case did not pass")
    session = Path(row["session"])
    index = folder / name
    identifier = row["runId"]
    if (session.parent != folder.parent or session.is_symlink() or index.is_symlink()
            or not valid_session_name(session.name, mode)
            or index.read_text().strip() != str(session)
            or not re.fullmatch("[0-9a-f-]{36}", identifier)
            or (session / "run-id").read_text().strip() != identifier
            or (session / "mode").read_text().strip() != mode
            or (session / "exit-code").read_text().strip() != "0"):
        raise ValueError(f"Invalid {mode} session index")
    detail = document(session / "daily-result.json")
    profile = document(session / "case.json")
    expected = plans.verify_snapshot(folder, name, row.get("planSha256"))
    if plans.ARTIFACT[expected["connector"]] != kind:
        raise ValueError("Untrusted case definition")
    image = row["resources"]["image"]
    if (detail["runId"] != identifier or detail["mode"] != mode or detail["exitCode"] != 0
            or detail["status"] != "passed" or detail["phase"] != "passed"
            or profile["id"] != name or profile["connector"] != expected["connector"]
            or any(profile.get(key) != expected.get(key)
                   for key in ("engine", "model", "layerwise", "transfer_mode", "workflow", "acceptance",
                               "prompt", "report_version", "verifier_sha256", "suite", "npu_policy", "checkpoint", "image_recipe",
                               "minimum_deltas", "max_model_len", "max_answer_tokens", "reasoning_parser",
                               "engine_options", "backend"))
            or not re.fullmatch("sha256:[0-9a-f]{64}", image)
            or (session / "image-id.txt").read_text().strip() != image):
        raise ValueError("Case or pinned image mismatch")
    checkpoints.verify(expected, profile)
    resources = row["resources"]
    if ("modelConfigSha256" in resources and
            (not re.fullmatch("[0-9a-f]{64}", resources["modelConfigSha256"])
             or resources["modelConfigSha256"] != profile.get("model_config_sha256")
             or resources.get("checkpointQuantization") != profile.get("checkpoint_quantization")
             or resources.get("imageRecipe") != profile.get("image_recipe"))):
        raise ValueError("Host and container checkpoint or image recipe mismatch")
    if (("tensor_parallel_size" in expected and
            profile.get("tensor_parallel_size") != expected["tensor_parallel_size"])
            or profile.get("expert_parallel") != expected.get("expert_parallel")):
        raise ValueError("Engine parallelism mismatch")
    run = session / identifier
    if "tpSize" in resources and profile.get("tensor_parallel_size") != resources["tpSize"]:
        raise ValueError("Unexpected tensor parallel size")
    verify_engine_args(run, dict(expected, tensor_parallel_size=profile["tensor_parallel_size"]))
    history = verify_run(run, name, expected, mode)
    if any(row.get(key) != value for key, value in history.items()):
        raise ValueError("Changed workflow history")
    releases.verify_local(kind, candidate, run / "output", installed=True)
    return identifier
