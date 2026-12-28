"""Audit a completed case against the frozen plan, independent of notification and release policy."""
import workspace
import json
from pathlib import Path
import re

from matrix import plans
import npu_policy
import checkpoints
from engine_adapters import required_flags
from connector_adapters import transfer_options
from fake_store import transfer_config
from scenarios import engine_logs
import releases
from report_checks import resolved_profile, verify_assertions
from evidence import document, valid_session_name, workflow_evidence


def verify_run(run, name, profile, mode):
    history = workflow_evidence(run, profile["workflow"], mode)
    verify_assertions(run / "output", name, profile)
    return history


def verify_transfer(args, profile, phase, output=Path(".")):
    """Parse the recorded argv. A different transport cannot stand in for the selected one."""
    target = output / (f"{phase}-ucm.yaml" if "kv_ns_ids" in profile else "ucm.yaml")
    expected = transfer_options(profile, transfer_config(target))
    prefixes = ("--kv-transfer-", "--hicache-", "--enable-hierarchical-cache", "--unified-cache-",
                "--enable-unified-cache-", "--no-enable-unified-cache-", "--no-enable-hierarchical-cache")
    # Compare full flag tokens so duplicates, --flag=value and mixed backends cannot be hidden.
    if sorted(arg for arg in args if arg.replace("_", "-").startswith(prefixes)) != sorted(expected):
        raise ValueError(f"{phase} missing, conflicting or ambiguous transfer flags")
    for flag, required in expected.items():
        i = args.index(flag) + 1
        value = args[i] if i < len(args) and not args[i].startswith("--") else None
        if isinstance(required, dict):
            if value is None:
                raise ValueError(f"{phase} missing {flag}")
            # Strict keys and typed JSON equality (Python considers True equal to 1).
            value = plans.read(Path(f"{phase}-transfer.json"), value)
        if plans.digest(value) != plans.digest(required):
            raise ValueError(f"{phase} transfer option mismatch: {flag}")


def verify_layout(args, checks, phase):
    """Only the canonical parallel flags from the plan may set the launch layout."""
    declared = {group[0] for group, _ in checks}
    for token in args:
        flag = token.partition("=")[0].replace("_", "-")
        if (flag in {"--tensor-parallel-size", "--data-parallel-size", "--pipeline-parallel-size",
                     "--expert-parallel-size", "--attn-dp-size", "--enable-expert-parallel",
                     "--no-enable-expert-parallel", "--enable-dp-lm-head", "--no-enable-dp-lm-head"}
                or re.fullmatch(r"--[tdep]p(?:-size)?|-[tdep]p[0-9]*", flag)):
            if token not in declared:
                raise ValueError(f"{phase} 未声明的并行参数 {flag}")


def verify_engine_args(run, profile):
    """Check actual first-start and restart arguments, including the quantized TP layout."""
    checks = []
    memory = npu_policy.arguments(profile)
    if memory:
        checks.append((memory, "显存"))
    checks.extend(required_flags(profile))
    audit_transfer = profile.get("report_version") == 2 or profile.get("transfer_mode") in (
        "layerwise_ranges", "direct_prefetch")
    if not checks and not audit_transfer:
        return
    for phase in engine_logs(profile):
        args = json.loads((run / "output" / (phase + "-argv.json")).read_text())
        if not isinstance(args, list) or not all(isinstance(x, str) for x in args):
            raise ValueError(f"{phase} 启动参数无效")
        if audit_transfer:
            verify_transfer(args, profile, phase, run / "output")
        if (profile.get("expert_parallel") is False
                and any(arg.split("=", 1)[0] in ("--enable-expert-parallel", "-ep") for arg in args)):
            raise ValueError(f"{phase} 专家并行与站点配置不符")
        if profile.get("report_version") == 2:
            verify_layout(args, checks, phase)
        for expected, label in checks:
            flag = expected[0]
            if flag in ("--enable-prefix-caching", "--no-enable-prefix-caching") and sum(
                    arg.split("=", 1)[0] in ("--enable-prefix-caching", "--no-enable-prefix-caching")
                    for arg in args) != 1:
                raise ValueError(f"{phase} 本地前缀缓存参数冲突")
            if (args.count(flag) != 1 or any(x.startswith(flag + "=") for x in args)
                    or args[args.index(flag):args.index(flag) + len(expected)] != expected):
                raise ValueError(f"{phase} {label}参数与站点配置不符")


def verify_store(run, expected):
    if "kv_ns_ids" not in expected:
        return
    from fake_store import check_store
    output = run / "output"
    for phase in engine_logs(expected):
        args = json.loads((output / (phase + "-argv.json")).read_text(encoding="utf-8"))
        saved = output / (phase + "-ucm.yaml")
        if args.count("--kv-transfer-config") != 1:
            raise ValueError("Missing UCM transfer arguments")
        transfer = plans.read(Path(f"{phase}-transfer.json"), args[args.index("--kv-transfer-config") + 1])
        if (transfer.get("kv_connector") != "DailyConnector"
                or transfer["kv_connector_extra_config"]["UCM_CONFIG_FILE"] != str(saved)):
            raise ValueError("UCM transfer configuration mismatch")
        config = plans.read(saved)
        connector, = config["ucm_connectors"]
        store = connector["ucm_connector_config"]
        check_store(store)
        if (config.get("use_layerwise") is not False or store.get("kv_ns_ids") != expected["kv_ns_ids"]):
            raise ValueError("FAWA store namespace or transfer mode mismatch")


def verify_case(folder, name, row, candidate, *, kind, mode):
    """Re-read the trusted host's session index, assertions and actual package before approval."""
    if (row["status"] != "passed" or row["phase"] != "passed"
            or row["exitCode"] != 0 or row["processExit"] != 0):
        raise ValueError("Case did not pass")
    session = Path(row["session"])
    index = workspace.index(folder, name)
    identifier = row["runId"]
    if (not workspace.owns(index, session) or (session / identifier).is_symlink()
            or not valid_session_name(session.name, mode)
            or index.read_text().strip() != str(session)
            or not re.fullmatch("[0-9a-f-]{36}", identifier)
            or (session / "run-id").read_text().strip() != identifier
            or (session / "mode").read_text().strip() != mode
            or (session / "exit-code").read_text().strip() != "0"):
        raise ValueError(f"Invalid {mode} session index")
    detail = document(session / "daily-result.json")
    profile = plans.read(session / "case.json")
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
                               "engine_options", "backend", "data_parallel_size", "kv_ns_ids", "base_image", "weight_format"))
            or not re.fullmatch("sha256:[0-9a-f]{64}", image)
            or (session / "image-id.txt").read_text().strip() != image):
        raise ValueError("Case or pinned image mismatch")
    checkpoints.verify(expected, profile)
    resources = row["resources"]
    if expected.get("weight_format") and (
            "modelConfigSha256" not in resources or
            resources.get("quantizationDescriptionSha256") != profile.get("quantization_description_sha256")):
        raise ValueError("Host and container checkpoint descriptor mismatch")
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
    if "data_parallel_size" in expected and resources.get("dpSize") != expected["data_parallel_size"]:
        raise ValueError("Unexpected data parallel size")
    resolved = resolved_profile(session, expected, profile, resources)
    verify_store(run, resolved)
    verify_engine_args(run, resolved)
    history = verify_run(run, name, resolved, mode)
    if any(row.get(key) != value for key, value in history.items()):
        raise ValueError("Changed workflow history")
    releases.verify_local(kind, candidate, run / "output", installed=True)
    return identifier
