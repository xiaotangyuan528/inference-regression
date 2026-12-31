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
from scenarios import engine_logs, combined
import releases
from report_checks import components, resolved_profile, verify_assertions
from evidence import document, partial_script, valid_session_name, workflow_evidence


def verify_run(run, name, profile, mode, resources=None, *, partial_code=0):
    spec = profile.get("performance", {})
    if spec and mode != "script":
        raise ValueError("Performance requires the Script controller")
    if partial_code:
        if not combined(spec):
            raise ValueError("Partial results require a combined test plan")
        history, steps = partial_script(run, profile["workflow"], partial_code)
    else:
        history = workflow_evidence(run, profile["workflow"], mode)
    if combined(spec):
        if not partial_code:
            steps = document(run / "result.json")["steps"]
        history["testStatus"], measurement = components(run / "output", name, profile, steps)
    else:
        measurement = verify_assertions(run / "output", name, profile)
    issues = profile.get("test_issues")
    if issues:
        # A valid run can prove only the component actually executed.
        if not spec and set(issues) == {"performance"}:
            history["testStatus"] = dict(functional="passed", performance="incomplete")
        elif combined(spec) and not spec["functional"] and set(issues) == {"functional"}:
            history["testStatus"]["functional"] = "incomplete"
        else:
            raise ValueError("Inconsistent component availability")
        history["testIssues"] = issues
    if measurement:
        history["performance"] = performance_result(run, profile, measurement, resources)
    return history


def performance_result(run, profile, measurement, resources):
    """Compare realized inputs, including any memory adjustment on a shared host."""
    from fake_store import check_store
    session, output = run.parent, run / "output"
    actual = plans.read(session / "case.json")
    spec = profile["performance"]
    if actual.get("performance") != spec:
        raise ValueError("Performance workload mismatch")
    cfg = plans.read(output / "ucm.yaml")
    connector, = cfg["ucm_connectors"]
    store = connector["ucm_connector_config"]
    check_store(store)
    if (cfg.get("use_layerwise") is not True or store.pop("asu_fake_backend_path") != str(output / "cache")
            or store.get("asu_fake_backend_complete_immediately") is not False):
        raise ValueError("Unexpected performance store")
    # The port and UCM_CONFIG_FILE vary by session. verify_transfer checks the entire transfer flag.
    launches = []
    for phase in engine_logs(profile):
        args = json.loads((output / (phase + "-argv.json")).read_bytes())
        verify_transfer(args, profile, phase, output)
        args[args.index("--port") + 1] = "<port>"
        args[args.index("--kv-transfer-config") + 1] = "<ucm.yaml>"
        launches.append(args)
    if any(argv != launches[0] for argv in launches):
        raise ValueError("Engine options changed on restart")
    machine = {key: resources[key] for key in (
        "cardModels", "totalHBMmb", "exclusive", "modelPath", "modelVariant", "weightBytes", "launchEnv")}
    common = dict(machine=machine,
                  wheel=plans.read(output / "wheel-result.json")["sha256"],
                  image=(session / "image-id.txt").read_text().strip(),
                  devices=(session / "physical-npus.txt").read_text().strip(),
                  framework=(session / "framework-commit.txt").read_text().strip(),
                  model=actual["model_config_sha256"], quantization=actual.get("quantization_description_sha256"),
                  argv=launches[0], store=cfg)
    def result(item, params):
        inputs = {k: v for k, v in item["inputs"].items() if k != "manifestSha256"}
        workload = {k: v for k, v in params.items() if k != "cache"}
        digest = plans.digest(dict(common, inputs=inputs, workload=workload))
        return dict(item, workload=params, comparisonKey=digest,
                    totalTokensPerSecondPerNpu=item["throughput"]["Total Token Throughput"] / len(machine["cardModels"]))

    if combined(spec):
        from perf_plan import windows
        return {w["cache"]: result(measurement[w["cache"]], w) for w, _, _ in windows(profile)
                if w["cache"] in measurement}
    return result(measurement, spec)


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
    """Only canonical plan flags may set the parallel layout, context and quantization."""
    declared = {group[0] for group, _ in checks}
    for token in args:
        if not token.startswith("-"):
            continue
        flag = token.partition("=")[0].replace("_", "-")
        # vLLM accepts underscore aliases and dotted updates to nested JSON options.
        # One canonical argument must be the only source of each recorded setting.
        root = flag.partition(".")[0]
        if ((root in declared and token != root)
                or (root.startswith("--no-") and "--" + root[5:] in declared)
                or (root.startswith("--") and "--no-" + root[2:] in declared)):
            raise ValueError(f"{phase} 引擎参数冲突 {flag}")
        if flag in {"--max-model-len", "--context-length", "--context-len", "--quantization", "-q"} and token not in declared:
            raise ValueError(f"{phase} 未声明的上下文或量化参数 {flag}")
        if (flag in {"--mamba-cache-mode", "--enable-chunked-prefill", "--no-enable-chunked-prefill"}
                and token not in declared):
            raise ValueError(f"{phase} 未声明的缓存或分块预填充参数 {flag}")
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
        if checkpoints.indexed(profile):
            paths = [a for a in args if a.partition("=")[0].replace("_", "-") in {"--model", "--model-path"}]
            if profile["engine"] == "sglang":
                mounted = paths == ["--model-path"] and args[1:5] == [
                    "-m", "sglang.launch_server", "--model-path", "/models/daily"]
            else:
                mounted = not paths and args[:3] == ["vllm", "serve", "/models/daily"]
            if not mounted:
                raise ValueError(f"{phase} 引擎未使用已核对的模型挂载")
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
                    arg.split("=", 1)[0].replace("_", "-") in ("--enable-prefix-caching", "--no-enable-prefix-caching")
                    for arg in args) != 1:
                raise ValueError(f"{phase} 本地前缀缓存参数冲突")
            if args.count(flag) != 1 or any(x.startswith(flag + "=") for x in args):
                raise ValueError(f"{phase} {label}参数缺失或冲突")
            start = args.index(flag)
            end = start + len(expected)
            if args[start:end] != expected or (len(expected) == 1 and end < len(args) and not args[end].startswith("-")):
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


def verify_case(folder, name, row, candidate, *, kind, mode, partial=False):
    """Only the archive viewer can request a partial replay. Approval always requires success."""
    code = row["processExit"]
    if partial:
        if mode != "script" or row["status"] not in ("failed", "incomplete") or code not in (0, 1, 2):
            raise ValueError("Invalid partial case")
    elif row["status"] != "passed" or row["phase"] != "passed" or row["exitCode"] != 0 or code != 0:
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
            or (session / "exit-code").read_text().strip() != str(code)):
        raise ValueError(f"Invalid {mode} session index")
    detail = document(session / "daily-result.json")
    profile = plans.read(session / "case.json")
    expected = plans.verify_snapshot(folder, name, row.get("planSha256"))
    if expected.get("test_issues") and not partial:
        raise ValueError("An enabled test could not be planned")
    if plans.ARTIFACT[expected["connector"]] != kind:
        raise ValueError("Untrusted case definition")
    image = row["resources"]["image"]
    if (detail["runId"] != identifier or detail["mode"] != mode or detail["exitCode"] != code
            or detail["status"] != ("passed", "failed", "incomplete")[code]
            or (code == 0 and detail["phase"] != "passed")
            or profile["id"] != name or profile["connector"] != expected["connector"]
            or any(plans.digest(profile.get(key)) != plans.digest(expected.get(key))
                   for key in ("engine", "model", "layerwise", "expert_parallel", "transfer_mode", "workflow", "acceptance",
                               "prompt", "performance", "test_issues", "max_num_seqs", "report_version",
                               "verifier_sha256", "suite", "npu_policy", "checkpoint", "image_recipe",
                               "minimum_deltas", "max_model_len", "max_answer_tokens", "reasoning_parser",
                               "engine_options", "backend", "data_parallel_size", "kv_ns_ids", "base_image", "weight_format"))
            or not re.fullmatch("sha256:[0-9a-f]{64}", image)
            or (session / "image-id.txt").read_text().strip() != image):
        raise ValueError("Case or pinned image mismatch")
    checkpoints.verify(expected, profile)
    resources = row["resources"]
    checkpoints.verify_host(expected, profile, resources)
    npu_policy.verify_host_limits(expected, profile, resources)
    if checkpoints.indexed(expected) and (profile.get("model_path") != "/models/daily"
                                          or profile.get("model_type") != expected["model_type"]):
        raise ValueError("Unexpected model mount or type")
    if ("modelConfigSha256" in resources and
            (not re.fullmatch("[0-9a-f]{64}", resources["modelConfigSha256"])
             or resources["modelConfigSha256"] != profile.get("model_config_sha256")
             or resources.get("checkpointQuantization") != profile.get("checkpoint_quantization")
             or resources.get("imageRecipe") != profile.get("image_recipe"))):
        raise ValueError("Host and container checkpoint or image recipe mismatch")
    if ("tensor_parallel_size" in expected and
            profile.get("tensor_parallel_size") != expected["tensor_parallel_size"]):
        raise ValueError("Engine parallelism mismatch")
    run = session / identifier
    if "tpSize" in resources and profile.get("tensor_parallel_size") != resources["tpSize"]:
        raise ValueError("Unexpected tensor parallel size")
    if "data_parallel_size" in expected and resources.get("dpSize") != expected["data_parallel_size"]:
        raise ValueError("Unexpected data parallel size")
    resolved = resolved_profile(session, expected, profile, resources)
    verify_store(run, resolved)
    verify_engine_args(run, resolved)
    history = verify_run(run, name, resolved, mode, resources, partial_code=code)
    if (any(row.get(key) != value for key, value in history.items())
            or (combined(expected.get("performance", {})) and row.get("performance") != history.get("performance"))):
        raise ValueError("Changed workflow history")
    releases.verify_local(kind, candidate, run / "output", installed=True)
    return identifier
