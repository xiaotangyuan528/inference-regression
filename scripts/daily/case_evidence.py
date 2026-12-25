"""Audit a completed case against the frozen plan, independent of notification and release policy."""
import workspace
import json
from pathlib import Path
import re

from matrix import plans
import npu_policy
import checkpoints
from engine_adapters import required_flags
from connector_adapters import direct_linker
from scenarios import engine_logs
import releases
from report_checks import verify_assertions
from evidence import document, valid_session_name, workflow_evidence


def verify_run(run, name, profile, mode):
    history = workflow_evidence(run, profile["workflow"], mode)
    verify_assertions(run / "output", name, profile)
    return history


def verify_transfer(args, profile, phase):
    """Reject changed transfer modes and ambiguous duplicate options on either launch."""
    def value(flag):
        if (args.count(flag) != 1 or any(x.startswith(flag + "=") for x in args)
                or args.index(flag) + 1 >= len(args)):
            raise ValueError(f"{phase} missing or ambiguous {flag}")
        return args[args.index(flag) + 1]

    if profile["engine"] == "sglang":
        if (args.count("--enable-unified-cache-external-linker") != 1 or "--enable-hierarchical-cache" in args
                or value("--unified-cache-external-linker-backend") != "dynamic"):
            raise ValueError(f"{phase} SGLang linker mismatch")
        spec = json.loads(value("--unified-cache-external-linker-config"))
        extra = spec.get("linker_extra_config") if isinstance(spec, dict) else None
        if (not isinstance(extra, dict) or spec != direct_linker(profile, extra)
                or (profile["connector"] == "ucm" and not extra.get("UCM_CONFIG_FILE"))):
            raise ValueError(f"{phase} SGLang transfer configuration mismatch")
    elif profile["connector"] == "mooncake":
        config = json.loads(value("--kv-transfer-config"))
        if config != {"kv_connector": "AscendStoreConnector",
                      "kv_role": "kv_both", "kv_connector_extra_config": {
                          "backend": "mooncake", "use_layerwise": True, "load_async": False}}:
            raise ValueError(f"{phase} Mooncake layer transfer mismatch")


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
        if profile.get("weight_format"):
            verify_transfer(args, profile, phase)
        if (profile.get("expert_parallel") is False
                and any(arg.split("=", 1)[0] in ("--enable-expert-parallel", "-ep") for arg in args)):
            raise ValueError(f"{phase} 专家并行与站点配置不符")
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
    direct = (expected.get("weight_format") and expected["connector"] == "ucm"
              and expected.get("transfer_mode") == "direct_batch_write_layer_load")
    if "kv_ns_ids" not in expected and not direct:
        return
    from fake_store import check_store
    output = run / "output"
    for phase in engine_logs(expected):
        args = json.loads((output / (phase + "-argv.json")).read_text(encoding="utf-8"))
        saved = output / (phase + "-ucm.yaml")
        if direct:
            flag = "--unified-cache-external-linker-config"
            if (args.count(flag) != 1 or args.index(flag) + 1 >= len(args)
                    or json.loads(args[args.index(flag) + 1]) != direct_linker(
                        expected, {"UCM_CONFIG_FILE": str(saved)})):
                raise ValueError(f"{phase} UCM Direct Linker configuration mismatch")
            config = plans.read(saved)
            connector, = config["ucm_connectors"]
            store = connector["ucm_connector_config"]
            check_store(store)
            if (config.get("use_layerwise") is not expected["layerwise"]
                    or store.get("asu_fake_backend_path") != str(output / "cache")
                    or store.get("asu_fake_backend_complete_immediately") is not False
                    or store.get("storage_backends") != str(output / "direct-storage")):
                raise ValueError(f"{phase} UCM FAKE store or transfer mode mismatch")
            continue
        if args.count("--kv-transfer-config") != 1:
            raise ValueError("Missing UCM transfer arguments")
        transfer = json.loads(args[args.index("--kv-transfer-config") + 1])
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
    verify_store(run, expected)
    verify_engine_args(run, dict(expected, tensor_parallel_size=profile["tensor_parallel_size"]))
    history = verify_run(run, name, expected, mode)
    if any(row.get(key) != value for key, value in history.items()):
        raise ValueError("Changed workflow history")
    releases.verify_local(kind, candidate, run / "output", installed=True)
    return identifier
