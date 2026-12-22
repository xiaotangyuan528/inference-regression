"""Audit a completed case against the frozen plan, independent of notification and release policy."""
import json
from pathlib import Path
import re

from matrix import plans
import npu_policy
import checkpoints
from engine_adapters import required_flags
from scenarios import engine_logs, invocations, REPORTS
import reference_data
import releases
from criteria import valid_report
from evidence import document, valid_session_name, workflow_evidence


def verify_run(run, name, profile, mode):
    history = workflow_evidence(run, profile["workflow"], mode)
    verify_assertions(run / "output", name, profile)
    return history


def verify_sample(output, profile, node, question, directory, report):
    """Re-score each response and bind its IO to the exact producing request."""
    writer = output / node.writer
    if "id" in question:
        writer = writer / "questions" / question["id"]
    scope = node.step if node.action == "request" else node.writer
    actual = {k: document(directory / (k + ".json")) for k in ("request", "response-1", "io", "observations")}
    if (actual["request"] != reference_data.payload(profile, question, scope)
            or not reference_data.score(actual["response-1"], question)
            or actual["observations"].get("missing_evidence")
            or actual["observations"].get("checks") != report["checks"]):
        raise ValueError("Invalid question, answer or cache observations")
    if node.action == "readback":
        objects = set(actual["io"]["objects"])
        if (not objects or not objects <= set(document(writer / "io.json")["objects"])
                or actual["request"] != document(writer / "request.json")):
            raise ValueError("Readback does not match the recorded write")
    return actual


def verify_assertions(output, name, profile):
    prompt = profile.get("prompt", {})
    for node in invocations(profile):
        if node.action not in REPORTS:
            continue
        root = output / node.step
        report = document(root / "test-report.json")
        if not valid_report(report, name, node.step, profile):
            raise ValueError(f"Invalid {node.step} assertions")
        if node.action == "verify":
            continue
        if "questions" not in prompt:
            # Historic single-question reports only retained the check totals.
            if "stepId" in report:
                verify_sample(output, profile, node, prompt, root, report)
            continue
        collected = {k: {} for k in ("request", "response-1", "io", "observations")}
        for question in reference_data.questions(prompt):
            key = question["id"]
            folder = root / "questions" / key
            sample = document(folder / "test-report.json")
            if (not valid_report(sample, name, node.step, dict(profile, prompt=question))
                    or sample["checks"] != report["checks"]):
                raise ValueError(f"Invalid {node.step} sample {key}")
            actual = verify_sample(output, profile, node, question, folder, sample)
            for item in collected:
                collected[item][key] = actual[item]
        for item, values in collected.items():
            if document(root / (item + ".json")) != {"questions": values}:
                raise ValueError("Changed multi-question evidence")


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
                               "prompt", "verifier_sha256", "suite", "npu_policy", "checkpoint", "image_recipe",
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
    releases.verify_local(kind, candidate, run / "output")
    return identifier
