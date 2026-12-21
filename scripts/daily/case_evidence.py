"""Audit a completed case against the frozen plan, independent of notification and release policy."""
import json
from pathlib import Path
import re

from matrix import plans
import npu_policy
from scenarios import engine_logs
import releases
from criteria import phases, valid_report
from evidence import document, valid_session_name, workflow_evidence


def verify_run(run, name, profile, mode):
    history = workflow_evidence(run, profile["workflow"], mode)
    for phase in phases(profile):
        if not valid_report(document(run / "output" / phase / "test-report.json"), name, phase, profile):
            raise ValueError(f"Invalid {phase} assertions")
    return history


def verify_engine_args(run, profile):
    """Check actual first-start and restart arguments, including the quantized TP layout."""
    checks = []
    memory = npu_policy.arguments(profile)
    if memory:
        checks.append((memory, "显存"))
    if profile.get("model_variant", profile.get("variant")) == "w8a8":
        checks += [(["--quantization", "ascend"], "量化"),
                   (["--tensor-parallel-size", str(profile["tensor_parallel_size"])], "并行度")]
        if profile["expert_parallel"]:
            checks.append((["--enable-expert-parallel"], "专家并行"))
    if not checks:
        return
    for phase in engine_logs(profile):
        args = json.loads((run / "output" / (phase + "-argv.json")).read_text())
        if not isinstance(args, list) or not all(isinstance(x, str) for x in args):
            raise ValueError(f"{phase} 启动参数无效")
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
    expected = document(folder / "plans" / name / "case.json")
    if (expected["id"] != name or plans.digest(expected) != row.get("planSha256")
            or plans.ARTIFACT[expected["connector"]] != kind):
        raise ValueError("Untrusted case definition")
    image = row["resources"]["image"]
    if (detail["runId"] != identifier or detail["mode"] != mode or detail["exitCode"] != 0
            or detail["status"] != "passed" or detail["phase"] != "passed"
            or profile["id"] != name or profile["connector"] != expected["connector"]
            or any(profile.get(key) != expected.get(key)
                   for key in ("engine", "model", "layerwise", "transfer_mode", "workflow", "acceptance",
                               "prompt", "verifier_sha256", "suite", "npu_policy", "checkpoint"))
            or not re.fullmatch("sha256:[0-9a-f]{64}", image)
            or (session / "image-id.txt").read_text().strip() != image):
        raise ValueError("Case or pinned image mismatch")
    if expected.get("variant") == "w8a8" and (
            profile.get("model_variant") != "w8a8" or profile.get("quantization") != "ascend"
            or profile.get("tensor_parallel_size") != expected["tensor_parallel_size"]
            or not re.fullmatch("[0-9a-f]{64}", profile.get("quantization_description_sha256", ""))):
        raise ValueError("W8A8 checkpoint or parallelism mismatch")
    run = session / identifier
    verify_engine_args(run, expected)
    history = verify_run(run, name, expected, mode)
    if any(row.get(key) != value for key, value in history.items()):
        raise ValueError("Changed workflow history")
    releases.verify_local(kind, candidate, run / "output")
    return identifier
