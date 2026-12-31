"""Compile suite inputs once on the host. No test code is imported during discovery."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys

from criteria import adapter_checks, COMMON
from connector_adapters import ARTIFACTS as ARTIFACT, validate as validate_connector
from engine_adapters import ENGINES, validate_launch
import assignment
import reference_data
from assignment import CASE_ID, NAME
import checkpoints
import connector_adapters
import runtime_limits
from scenarios import MANDATORY as REQUIRED_STEPS, ordered, workflow
import npu_policy

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / "config/nightly.yaml"
POLICY = ROOT / "config/release.yaml"
CASES = ROOT / "testcases"
PHASES = tuple(COMMON)  # Compatibility for legacy tooling. Active phases come from the scenario.
PARAMS = {"max_model_len", "max_answer_tokens", "quantization", "expert_parallel", "backend",
          "scenario", "dataset", "variant", "npu_count", "tensor_parallel_size", "reasoning_parser"}
TIMINGS = runtime_limits.FIELDS


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _pairs(items):
    data = {}
    for key, value in items:
        if not isinstance(key, str) or key in data:
            raise ValueError("Duplicate or non-string key in daily configuration")
        data[key] = value
    return data


def _yaml(raw):
    # The offline host kit ships only the pinned pure Python parser. No pip on A2.
    dependency = ROOT / ".daily-deps/pyyaml.zip"
    if dependency.is_file() and str(dependency) not in sys.path:
        sys.path.insert(0, str(dependency))
    try:
        import yaml
    except ImportError:
        raise ValueError("Install requirements-daily.txt or use the offline A2 kit") from None

    class Loader(yaml.SafeLoader):
        def compose_node(self, parent, index):
            if self.check_event(yaml.AliasEvent):
                raise ValueError("YAML aliases are not supported")
            return super().compose_node(parent, index)

        def construct_mapping(self, node, deep=False):
            return _pairs(self.construct_pairs(node, deep=deep))

    try:
        return yaml.load(raw, Loader=Loader)
    except (yaml.YAMLError, RecursionError):
        raise ValueError("Invalid YAML") from None


def read(path, raw=None):
    if raw is None:
        raw = path.read_bytes()
    try:
        data = (json.loads(raw, object_pairs_hook=_pairs) if path.suffix == ".json" else _yaml(raw))
        if not isinstance(data, dict):
            raise ValueError("Expected a mapping")
        # Reject timestamps, sets and non-finite numbers before writing the immutable plan.
        digest(data)
        return data
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError(f"{path.name}: {exc}") from None


def keys(mapping, allowed, label):
    if not isinstance(mapping, dict) or set(mapping) - allowed:
        raise ValueError(f"Invalid or unknown fields in {label}")


def names(values, pattern=NAME, label="names"):
    if (not isinstance(values, list) or not values
            or not all(isinstance(v, str) and pattern.fullmatch(v) for v in values)
            or len(set(values)) != len(values)):
        raise ValueError(f"Expected distinct, nonempty {label}")
    return values


def beneath(root, *parts):
    target = root.joinpath(*parts)
    try:
        valid = not target.is_symlink() and target.resolve().is_relative_to(root.resolve())
    except RuntimeError:
        # Some pathlib versions report a symlink loop as RuntimeError.
        valid = False
    if not valid:
        raise ValueError("Path outside the configured test directory or symbolic link")
    return target


def rules():
    policy = read(POLICY)
    keys(policy, {"scope", "wheel_required", "weekday", "eligible_modes"}, "release policy")
    modes = names(policy["eligible_modes"], label="release modes")
    for mode in modes:
        execution_mode({"mode": mode})
    scope = names(policy["scope"], CASE_ID)
    required = names(policy["wheel_required"], CASE_ID)
    if (not set(required) <= set(scope) or type(policy["weekday"]) is not int
            or not 1 <= policy["weekday"] <= 7):
        raise ValueError("Invalid release scope or weekday")
    return policy


def checks(data, label, phases):
    keys(data, set(phases), label)
    return {phase: names(data[phase], re.compile(r"[\w:.-]+"), label) for phase in phases}


def dataset(path):
    return reference_data.validate(read(path))


def profile_rule(case, required, *, explicit=False):
    """Resolve one consumer. Two engines may use different exports of the same model."""
    if not isinstance(required, dict):
        raise ValueError("Invalid required_bindings")
    if case["model"] not in required:
        return None
    entries = required[case["model"]]
    selected = None
    for rule in entries if isinstance(entries, list) else [entries]:
        if not isinstance(rule, dict):
            raise ValueError("Invalid required profile for " + case["model"])
        # A broken row with an identifiable connector must not affect other consumers.
        connector = rule.get("connector")
        if explicit and isinstance(connector, str) and connector in ARTIFACT and connector != case["connector"]:
            continue
        if not isinstance(rule.get("engine"), str) or rule["engine"] not in ENGINES:
            raise ValueError("Invalid required profile for " + case["model"])
        if case["engine"] != rule["engine"]:
            continue
        if "connector" in rule:
            if not isinstance(connector, str) or connector not in ARTIFACT:
                raise ValueError("Invalid required profile connector")
            if case["connector"] != rule["connector"]:
                continue
        fields = {"engine", "connector", "variant", "tensor_parallel_size", "profile"}
        if explicit:
            fields.update({"evidence_path", "checkpoint_id", "cpu_offload"})
            if not rule.get("connector") or not rule.get("evidence_path"):
                raise ValueError("profile_set requires connector and evidence_path")
        keys(rule, fields, "required_bindings")
        if (not isinstance(rule.get("profile"), str) or not NAME.fullmatch(rule["profile"])
                or not isinstance(rule.get("variant", "default"), str)
                or not NAME.fullmatch(rule.get("variant", "default"))
                or type(rule.get("tensor_parallel_size", 1)) is not int or rule.get("tensor_parallel_size", 1) < 1):
            raise ValueError("Invalid required profile for " + case["model"])
        if (case.get("variant", "default") == rule.get("variant", "default")
                and ("tensor_parallel_size" not in rule or case.get("tensor_parallel_size") == rule["tensor_parallel_size"])):
            if selected:
                raise ValueError("Ambiguous required profile for " + case["model"])
            selected = rule
    return selected


def default_binding(case, engine):
    """A new case inherits the launch profile of the same engine, weights and TP layout."""
    variants = engine.get("variants", [])
    if not isinstance(variants, list):
        raise ValueError("Invalid engine variants")
    selected = None
    fields = {"model", "variant", "tensor_parallel_size"}
    for entry in variants:
        # An unidentifiable row affects the engine. Once the model or connector
        # is known, only its consumers should see a malformed binding.
        if (not isinstance(entry, dict) or not isinstance(entry.get("model"), str)
                or not NAME.fullmatch(entry["model"])):
            raise ValueError("Invalid environment binding model")
        if entry["model"] != case["model"]:
            continue
        if "connector" in entry:
            if not isinstance(entry["connector"], str) or entry["connector"] not in ARTIFACT:
                raise ValueError("Invalid environment binding connector")
            if entry["connector"] != case["connector"]:
                continue
        keys(entry, fields | {"image", "expert_parallel", "profile", "connector"}, "environment binding")
        if not (fields <= set(entry) or set(entry) - {"connector"} == {"model", "profile"}):
            raise ValueError("Incomplete environment binding")
        if fields <= set(entry) and (type(entry["tensor_parallel_size"]) is not int
                                     or entry["tensor_parallel_size"] < 1
                                     or not isinstance(entry["variant"], str) or not NAME.fullmatch(entry["variant"])):
            raise ValueError("Invalid environment binding variant or tensor_parallel_size")
        # Model-only bindings select the default variant. Their profile supplies TP,
        # so spelling out the same TP in a case must not silently unbind the model.
        if (case.get("variant", "default") == entry.get("variant", "default")
                and ("tensor_parallel_size" not in entry
                     or case.get("tensor_parallel_size") == entry["tensor_parallel_size"])):
            if selected is not None:
                raise ValueError("Ambiguous environment binding")
            selected = entry
    return selected


def launch_binding(case, bindings, env):
    engine = bindings.get(case["engine"], {})
    keys(engine, {"image", "variants"}, "engine bindings")
    base = profile_rule(case, env.get("required_bindings", {}))
    override = None
    if "selected_profiles" in env:
        # Opt-in sets are closed. Keep mandatory legacy bindings, never silently
        # substitute an unbound engine or a different cache path for a missing row.
        override = profile_rule(case, env["selected_profiles"]["bindings"], explicit=True)
        if bool(override) == bool(base):
            raise ValueError(f"Missing or conflicting profile_set binding for {case['model']} / {case['engine']}")
    selected = override or default_binding(case, engine)
    if base and (not selected or selected.get("profile") != base["profile"]):
        raise ValueError(f"Missing required profile binding for {case['model']}: {base['profile']}")
    if selected is not None and env.get("require_bound_profiles", False) and "profile" not in selected:
        raise ValueError(f"Missing required profile in binding for {case['model']}")
    selected = selected or {}
    if not override:
        case.setdefault("image", selected.get("image", engine.get("image")))
    if "expert_parallel" in selected:
        case["expert_parallel"] = selected["expert_parallel"]
    if "profile" not in selected:
        return None, None
    profile = selected["profile"]
    profiles = env.get("profiles", {})
    if not isinstance(profile, str) or not NAME.fullmatch(profile) or not isinstance(profiles, dict):
        raise ValueError("Invalid environment profile binding")
    if profile not in profiles:
        if base or override or env.get("require_bound_profiles", False):
            raise ValueError(f"Missing required environment profile: {profile}")
        return None, None
    if not profiles[profile]:
        raise ValueError(f"Empty environment profile: {profile}")
    return profiles[profile], override


# Preserve the declared scenario when an opt-in deployment supplies launch parameters.
PROFILE_INPUTS = {"npu_count", "tensor_parallel_size", "quantization", "reasoning_parser",
                  "weight_format", "transfer_mode", "checkpoint", "max_model_len"}


def compile_case(root, suite, name, defaults=None, *, environment=None, bindings=None, env=None,
                 declared_inputs=None, functional=True, allow_partial=False):
    """Resolve shared defaults, scenario and data, without reading sibling cases."""
    folder = beneath(root, suite, name)
    spec = read(beneath(folder, "case.yaml"))
    if defaults is None:
        defaults = read(beneath(root, suite, "suite.yaml")).get("defaults", {})
    keys(defaults, PARAMS, "suite defaults")
    keys(spec, PARAMS | {"id", "engine", "connector", "image", "model", "model_type",
                         "layerwise", "transfer_mode", "supported_variants", "acceptance", "checkpoint",
                         "runtime", "verifier", "minimum_deltas", "resource_profiles"}, name)
    if spec.get("id") != name:
        raise ValueError("Case ID must match its directory")
    files = spec.pop("resource_profiles", {})
    if (not isinstance(files, dict) or any(not NAME.fullmatch(k)
            or not isinstance(v, str) or not NAME.fullmatch(v) or not v.endswith(".yaml")
            for k, v in files.items())):
        raise ValueError("resource_profiles 仅允许环境名和本用例目录内的 YAML 文件名")
    case = {**defaults, **spec}
    if bindings is None:
        bindings = read(ROOT / "environments/bindings.yaml")
    if env is None:
        env = read(beneath(ROOT / "environments", environment + ".yaml")) if environment else {}
    binding, override = launch_binding(case, bindings, env)
    if override and declared_inputs is not None:
        declared_inputs[name] = {k: case[k] for k in PROFILE_INPUTS if k in case}
        declared_inputs[name].setdefault("quantization", None)
    if "selected_profiles" in env and environment in files:
        raise ValueError("profile_set conflicts with case-local resource_profiles")
    tuning = files.get(environment, binding)
    if "transfer_mode" in case and not isinstance(case["transfer_mode"], str):
        raise ValueError("Invalid transfer_mode")
    if tuning is not None:
        if not isinstance(tuning, str) or not NAME.fullmatch(tuning) or not tuning.endswith(".yaml"):
            raise ValueError("Invalid environment profile name")
        if tuning.startswith("profile.") or environment not in files:
            case["resource_profile"] = read(beneath(ROOT / "environments", "profiles", environment, tuning))
            case["resource_profile_source"] = f"environments/profiles/{environment}/{tuning}"
        else:  # Older suites may keep an intentionally case-specific override.
            case["resource_profile"] = read(beneath(folder, tuning))
            case["resource_profile_source"] = f"{suite}/{name}/{tuning}"
        settings = case["resource_profile"]
        if not settings:
            raise ValueError(f"Empty resource profile: {tuning}")
        if override and (not isinstance(settings, dict) or not settings.get("image")):
            raise ValueError(f"Explicit profile_set binding requires its own image: {tuning}")
        if "transfer_mode" in settings and not isinstance(settings["transfer_mode"], str):
            raise ValueError("Invalid profile transfer_mode")
        if isinstance(settings, dict):
            for key in ("engine_options", "expert_parallel", "image_recipe", "image", "base_image",
                        "npu_count", "tensor_parallel_size", "data_parallel_size", "quantization",
                        "reasoning_parser", "kv_ns_ids", "weight_format", "transfer_mode"):
                if key in settings:
                    case[key] = settings.pop(key)
            # A hardware profile can narrow a generic model definition without changing other sites.
            for key in ("checkpoint", "max_model_len"):
                if key in settings:
                    if key in spec:
                        raise ValueError(f"Profile cannot replace explicit case {key}")
                    case[key] = settings.pop(key)
            if "checkpoint_directory" in settings:
                case["checkpoint"] = {**case.get("checkpoint", {}), "directory": settings.pop("checkpoint_directory")}
            if "image_recipe" in case and (case["engine"] != "vllm_ascend"
                    or not isinstance(case["image_recipe"], str)
                    or not re.fullmatch("[0-9a-f]{40}", case["image_recipe"])):
                raise ValueError("Invalid vLLM-Ascend image recipe revision")
    # Compare the effective profile, after both binding and site defaults. A site
    # can supply a missing checkpoint directory, but cannot relabel one in the case.
    for key, declared in spec.items():
        actual = case[key]
        if key == "checkpoint" and isinstance(declared, dict):
            actual = {k: actual[k] for k in declared}
        if digest(actual) != digest(declared):
            raise ValueError(f"Profile conflicts with explicit case {key}")
    for key in ("image", "model", "model_type"):
        if not isinstance(case[key], str) or not NAME.fullmatch(case[key]):
            raise ValueError(f"Invalid {key}")
    for key in ("max_model_len", "npu_count", "tensor_parallel_size", "data_parallel_size"):
        if key in case and (type(case[key]) is not int or case[key] < 1):
            raise ValueError(f"Invalid {key}")
    if (type(case["expert_parallel"]) is not bool
            or type(case["layerwise"]) is not bool or case["backend"] != "FAKE"
            or case["connector"] not in ARTIFACT or case["engine"] not in ENGINES):
        raise ValueError("Unsupported engine, backend, connector or model settings")
    case.setdefault("quantization", None)
    for key in ("quantization", "reasoning_parser"):
        if case.get(key) is not None and not NAME.fullmatch(case[key]):
            raise ValueError(f"Invalid {key}")
    names(case.get("supported_variants", ["default"]))
    checkpoints.validate(case, NAME)
    validate_launch(case)
    validate_connector(case)
    if override:
        offload = case.get("engine_options", {}).get("engram_config", {}).get("cpu_offload", False)
        if (case.get("weight_format") != env["selected_profiles"]["weight_format"]
                or case.get("checkpoint", {}).get("id") != override.get("checkpoint_id")
                or offload is not override.get("cpu_offload", False)
                or connector_adapters.contract(case).collector != override["evidence_path"]):
            raise ValueError("Runtime profile conflicts with the selected profile_set")
        if offload and not npu_policy.HOST_LIMITS <= case["resource_profile"].keys():
            raise ValueError("CPU offload requires host memory and shared memory limits")
    keys(case.get("runtime", {}), TIMINGS, "case runtime")
    if any(type(v) is not int or v <= 0 for v in case.get("runtime", {}).values()):
        raise ValueError("Runtime settings must be positive integers")
    if "data_parallel_size" in case and not {"tensor_parallel_size", "npu_count"} <= case.keys():
        raise ValueError("Data parallelism requires explicit TP and device count")
    if ("tensor_parallel_size" in case and "npu_count" in case
            and case["tensor_parallel_size"] * case.get("data_parallel_size", 1) != case["npu_count"]):
        raise ValueError("TP × DP must match the requested device count")
    case.update(report_version=2, suite=suite)
    if not functional:
        return case
    try:
        return functional_profile(case.copy(), root, folder)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        if not allow_partial:
            raise
        # Only the functional inputs failed. No partially loaded verifier or prompt can leak.
        case["test_issues"] = {"functional": str(exc)}
        return case


def functional_profile(case, root, folder):
    """Only functional probes consume scenarios, assertions, questions and local verifiers."""
    for key in ("dataset", "scenario"):
        if not isinstance(case[key], str) or not NAME.fullmatch(case[key]):
            raise ValueError(f"Invalid {key}")
    if type(case["max_answer_tokens"]) is not int or not 0 < case["max_answer_tokens"] < case["max_model_len"]:
        raise ValueError("Invalid max_answer_tokens")
    minima = case.get("minimum_deltas", {})
    scenario = read(beneath(root, "common", "scenarios", case["scenario"] + ".yaml"))
    keys(scenario, {"steps", "required"}, "scenario")
    steps = ordered(scenario["steps"])
    phases = list(dict.fromkeys(step for step in steps if step in COMMON))
    keys(minima, set(phases), "minimum_deltas")
    for phase, metrics in minima.items():
        if (not isinstance(metrics, dict) or not metrics
                or any(not re.fullmatch("[a-zA-Z_:][a-zA-Z_:0-9]*", k)
                       or type(v) not in (int, float) or v <= 0 for k, v in metrics.items())):
            raise ValueError("Invalid minimum metric delta for " + phase)
    case["workflow"] = workflow(steps)
    shared = checks(scenario["required"], "scenario checks", phases)
    specific = checks(case["acceptance"], "case checks", phases)
    supported = adapter_checks(case)
    for phase in phases:
        if set(shared[phase] + specific[phase]) != supported[phase]:
            raise ValueError(f"Missing or unknown {phase} checks for this adapter")
    case["acceptance"] = {p: sorted(set(shared[p] + specific[p])) for p in phases}
    local = case["dataset"] == "local"
    path = (beneath(folder, "data.json") if local else
            beneath(root, "common", "datasets", case["dataset"] + ".json"))
    case["prompt"] = dataset(path)
    if "verifier" in case:
        if case["verifier"] != "verify.py":
            raise ValueError("Only a case-local verify.py can extend the assertions")
        source = beneath(folder, "verify.py").read_bytes()
        if not 0 < len(source) <= 65536:
            raise ValueError("Invalid verification module size")
        case["verifier_sha256"] = hashlib.sha256(source).hexdigest()
        if "verify" not in steps:
            case["workflow"] = workflow([*steps, "verify"])
    elif "verify" in steps:
        raise ValueError("verify requires a case-local verifier")
    return case


def definition(name, root=CASES, suite="kvclient"):
    if not isinstance(name, str) or not CASE_ID.fullmatch(name) or not NAME.fullmatch(suite):
        raise ValueError("Invalid suite or case ID")
    return compile_case(root, suite, name)


def discover(root, suites, defaults=None, *, tolerant=False):
    """Discover without importing tests. Only explicitly listed IDs may run."""
    catalog, active, present = {}, [], set()
    for suite in names(suites, label="suites"):
        folder = beneath(root, suite)
        manifest = beneath(folder, "suite.yaml")
        if not manifest.is_file():
            raise ValueError(f"缺少 {manifest}。核对 test_root、suites 和套件的 suite.yaml")
        data = read(manifest)
        if "mode" in data:
            raise ValueError(f"{manifest} 不能设置 mode，请在每日或站点配置中指定编排方式")
        keys(data, {"enabled_cases", "defaults"}, "suite")
        if defaults is not None:
            defaults[suite] = data.get("defaults", {})
        selected = names(data["enabled_cases"], CASE_ID, "enabled_cases")
        found = []
        for entry in folder.iterdir():
            if tolerant and not CASE_ID.fullmatch(entry.name):
                continue
            try:
                if entry.is_dir() and (entry / "case.yaml").exists():
                    found.append(entry.name)
            except OSError:
                if not tolerant:
                    raise
                found.append(entry.name)
        present.update(found)
        # Reserve missing IDs in the catalog, so an incomplete group stays visible.
        for name in names(sorted(set(found).union(selected)), CASE_ID, "case directories"):
            if name in catalog:
                raise ValueError(f"Duplicate case ID across suites: {name}")
            catalog[name] = suite
        active.extend(selected)
    if not tolerant and not present.intersection(active):
        raise ValueError(f"enabled_cases 中没有可读取的 case.yaml，请检查 {root} 下的 {active}")
    return catalog, active


def execution_mode(config):
    """Use one strategy for the entire batch. Never infer it from a missing credential."""
    return assignment.strategy(config.get("mode", "dsh"))


def merged_setting(overrides, key, base=None):
    """Read a mapping in isolation, even if unrelated cases cannot be compiled."""
    if base is None:
        base = read(DEFAULT) if overrides.get("version") == 2 else {}
    if key not in base and key not in overrides:
        return None
    if any(not isinstance(d.get(key, {}), dict) for d in (base, overrides)):
        raise ValueError(f"{key} must be a mapping")
    return {**base.get(key, {}), **overrides.get(key, {})}


def station_template(environment):
    """Return the bundled site file for an environment without consulting the installed station."""
    if not isinstance(environment, str) or not NAME.fullmatch(environment):
        raise ValueError("Expected a named environment")
    return beneath(ROOT, "config", environment + "-site.json")


def profile_set(cfg, env=None):
    """The environment owns the allowed combinations and their rollout status."""
    if "profile_set" not in cfg:
        return None
    environment = cfg["environment"] if "environment" in cfg else read(DEFAULT)["environment"]
    if not isinstance(environment, str) or not NAME.fullmatch(environment):
        raise ValueError("Expected a named environment")
    if env is None:
        env = read(beneath(ROOT, "environments", environment + ".yaml"))
    selected = cfg["profile_set"]
    sets = env.get("profile_sets", {})
    if (not isinstance(selected, str) or not NAME.fullmatch(selected) or not isinstance(sets, dict)
            or not isinstance(sets.get(selected), dict)):
        raise ValueError("Unknown profile_set for " + environment)
    data = sets[selected]
    if "trial_of" in data:
        # A trial may reuse one concrete station profile, never override its bindings or grant access.
        keys(data, {"trial_of"}, "profile_set")
        name = data["trial_of"]
        target = sets.get(name) if isinstance(name, str) and NAME.fullmatch(name) else None
        if not isinstance(target, dict) or target.get("trial_only") is not False:
            raise ValueError("Invalid profile_set trial_of for " + environment)
        data = dict(target, trial_only=True)
    keys(data, {"trial_only", "weight_format", "bindings"}, "profile_set")
    if (type(data.get("trial_only")) is not bool or not isinstance(data.get("weight_format"), str)
            or data["weight_format"] not in checkpoints.WEIGHT_FORMATS
            or not isinstance(data.get("bindings"), dict) or not data["bindings"]):
        raise ValueError("Invalid profile_set for " + environment)
    return data


def site_config(overrides, *, tolerant=False, perf_case=None):
    """Bind machine resources separately from the suite. Never accept an action or command here."""
    keys(overrides, {"version", "mode", "test_root", "suites", "environment", "build_wait_seconds",
                     "mooncake_sha", "build_poll_seconds", "defaults", "resources", "model_root", "models", "images",
                     "mooncake", "checkpoints", "assignments", "assignments_file", "station", "profile_set",
                     "enabled_cases", "artifacts", "workspace", "execution_order", "tests"}, "nightly or site configuration")
    base = read(DEFAULT)
    cfg = {**base, **overrides}
    if cfg.get("execution_order", "ready") not in ("assigned", "ready"):
        raise ValueError("execution_order 仅支持 assigned 或 ready")
    # A site may override one source without erasing the other global defaults.
    for key in ("workspace", "artifacts"):
        setting = merged_setting(overrides, key, base)
        if setting is not None:
            cfg[key] = setting
    keys(cfg.get("artifacts", {}), set(ARTIFACT.values()), "artifacts")
    if type(cfg["version"]) is not int or cfg["version"] != 2 or not NAME.fullmatch(cfg["environment"]):
        raise ValueError("Expected daily version 2 and a named environment")
    if "assignments_file" in cfg:
        location = cfg["assignments_file"]
        if "assignments" in cfg or not isinstance(location, str) or not location:
            raise ValueError("Use assignments or assignments_file, not both")
        path = Path(location)
        if not path.is_absolute():
            path = beneath(ROOT / "config", location)
        if path.is_symlink() or not path.is_file() or path.suffix not in (".yaml", ".yml", ".json"):
            raise ValueError("Missing or unsupported assignments_file")
        values = read(path)
        if set(values) != {"assignments"}:
            raise ValueError("Expected only assignments in the dispatch file")
        cfg.update(values)
    env_path = beneath(ROOT, "environments", cfg["environment"] + ".yaml")
    if not env_path.is_file():
        raise ValueError(f"缺少 {env_path}。请核对 environment 字段")
    env = read(env_path)
    keys(env, {"model_root", "models", "checkpoints", "mooncake", "resources", "images", "profiles", "engines",
               "require_bound_profiles", "required_bindings", "profile_sets"},
         "environment")
    if "profile_set" in cfg:
        env["selected_profiles"] = profile_set(cfg, env)
    engines = env.get("engines", {})
    keys(engines, set(ENGINES), "environment engines")
    if type(env.get("require_bound_profiles", False)) is not bool:
        raise ValueError("Expected a boolean require_bound_profiles")
    resources = {**env["resources"], **cfg.get("resources", {})}
    if "launch_env" in env["resources"] and "launch_env" in cfg.get("resources", {}):
        npu_policy.validate_launch(env["resources"]["launch_env"])
        npu_policy.validate_launch(cfg["resources"]["launch_env"])
        resources["launch_env"] = {**env["resources"]["launch_env"], **cfg["resources"]["launch_env"]}
    keys(resources, {"devices", "min_disk_gib", "min_free_hbm_mb", "shm_size", "card_model", "card_family"}
         | npu_policy.FIELDS, "resources")
    npu_policy.validate(resources)
    if "card_model" in resources and (not isinstance(resources["card_model"], str)
                                      or not NAME.fullmatch(resources["card_model"])):
        raise ValueError("resources.card_model 需填写 npu-smi info 中的卡型号")
    family = env["resources"].get("card_family")
    if ("card_family" in resources and (not isinstance(family, str)
            or not re.fullmatch(r"[A-Za-z0-9]+", family) or resources["card_family"] != family)):
        raise ValueError("card_family 必须由所选环境定义")
    timings = {**base["defaults"], **cfg.get("defaults", {})}
    keys(timings, TIMINGS, "daily defaults")
    path = Path(cfg["test_root"])
    if not path.is_absolute() and not (ROOT / path).resolve().is_relative_to(ROOT):
        raise ValueError("Relative test_root must stay within the checkout")
    root = (ROOT / path).resolve()
    model_root = PurePosixPath(cfg.get("model_root", env["model_root"]))
    if not model_root.is_absolute():
        raise ValueError("请在 model_root 填写模型根目录的绝对路径")
    if type(cfg["build_wait_seconds"]) is not int or cfg["build_wait_seconds"] <= 0:
        raise ValueError("Expected a positive build wait in seconds")
    if type(cfg["build_poll_seconds"]) is not int or not 1 <= cfg["build_poll_seconds"] <= 600:
        raise ValueError("build_poll_seconds 需为 1 至 600 的整数")
    images = {**read(ROOT / "environments/images.yaml"), **env.get("images", {}), **cfg.get("images", {})}
    suite_defaults = {}
    catalog, active = discover(root, cfg["suites"], suite_defaults, tolerant=tolerant)
    assigned = assignment.dispatch(cfg, None if tolerant else catalog, active, explicit_mode=overrides.get("mode"))
    for name in assigned.cases:
        catalog.setdefault(name, None)
    bindings = read(ROOT / "environments/bindings.yaml")
    result = dict(version=2, mode=assigned.mode, environment=assigned.environment, assignment=assigned.describe(),
                  test_root=str(root), suites=cfg["suites"],
                  defaults={**resources, **timings}, images=images, mooncake_sha=cfg["mooncake_sha"],
                  build_wait_seconds=cfg["build_wait_seconds"], build_poll_seconds=cfg["build_poll_seconds"],
                  enabled_cases=list(assigned.cases),
                  cases={}, catalog=catalog, errors={})
    for key in ("artifacts", "workspace", "execution_order", "profile_set"):
        if key in cfg:
            result[key] = cfg[key]
    tests = {}
    if "tests" in cfg:
        import perf_plan
        tests = perf_plan.select_tests(result, cfg["tests"], tolerant=tolerant)
        tests.pop(perf_case, None)  # An explicit --perf trial has its own workload and workflow.
    declared = {}
    for name, suite in catalog.items():
        if name in result.get("disabledTests", ()) or name in result["errors"]:
            continue
        try:
            if suite is None:
                raise ValueError("指派的用例不在当前套件中或缺少 case.yaml")
            functional, perf = tests.get(name, (True, None))
            profile = compile_case(root, suite, name, suite_defaults[suite], environment=cfg["environment"],
                                   bindings=bindings, env=env, declared_inputs=declared,
                                   functional=functional and name != perf_case,
                                   allow_partial=tolerant and perf is not None)
            tuning = profile.pop("resource_profile", {})
            profile_source = profile.pop("resource_profile_source", None)
            engine = profile["engine"]
            defaults = engines.get(engine, {})
            keys(defaults, {"base_image", "launch_env"}, f"engines.{engine}")
            if "base_image" in defaults:
                profile.setdefault("base_image", deepcopy(defaults["base_image"]))
            local = npu_policy.settings(engine, tuning, resources, cfg.get("resources", {}),
                                        engine_defaults=defaults)
            profile = npu_policy.bind(profile, {**resources, **local})
            model_path, source = checkpoints.locate(profile, model_root, cfg, env)
            row = dict(image=profile.pop("image"), model=model_path, model_source=source, **local,
                       variant=profile.get("variant", "default"), profile=profile, **profile.get("runtime", {}))
            if profile_source:
                row["resource_profile_source"] = profile_source
            count = profile.get("npu_count", profile.get("tensor_parallel_size"))
            if count:
                pool = resources["devices"]
                if not isinstance(pool, str) or not re.fullmatch(r"[0-9]+(,[0-9]+)*", pool):
                    raise ValueError("resources.devices 需要用逗号分隔的物理卡编号")
                cards = pool.split(",")
                if len(set(cards)) != len(cards) or count > len(cards):
                    raise ValueError(f"请检查 resources.devices，需要 {count} 张不同的已分配物理卡")
                row["devices"] = ",".join(cards[:count])
            service = connector_adapters.for_case(profile).master
            if service:
                row[service] = cfg.get(service, env.get(service, ""))
                if service in overrides:
                    row["site_master"] = True
            runtime_limits.resolve({**result["defaults"], **row})
            result["cases"][name] = row
        except (ValueError, KeyError, TypeError, OSError) as exc:
            result["errors"][name] = str(exc)
        except Exception as exc:
            if not tolerant:
                raise
            result["errors"][name] = f"用例组装失败 ({type(exc).__name__})"
    if declared:
        result["declared_inputs"] = declared
    if tests:
        perf_plan.configure_site(result, tests, tolerant=tolerant)
    return result


def shared_trial(data):
    """A transient override. Neither the installed site nor its default mode changes."""
    if data.get("version") != 2:
        raise ValueError("--shared 需要版本 2 的站点配置")
    return dict(data, resources={**data.get("resources", {}), "exclusive": False})


def load(path=DEFAULT, raw=None, *, shared=False, tolerant=False, perf_case=None):
    data = read(path, raw)
    if shared:
        data = shared_trial(data)
    if "version" not in data and "cases" in data:
        # Legacy sites keep their original selection, model paths and pins.
        keys(data, {"mode", "enabled_cases", "cases", "images", "defaults", "mooncake_sha",
                    "build_wait_seconds"}, "legacy daily configuration")
        if not isinstance(data["cases"], dict) or not data["cases"]:
            raise ValueError("Unknown or empty case list")
        for row in data["cases"].values():
            if isinstance(row, dict) and "profile" in row:
                raise ValueError("Profiles must come from the suite")
        execution_mode(data)
        return data
    if data.get("version") != 2:
        raise ValueError("Expected a v2 site configuration or a legacy cases mapping")
    return site_config(data, tolerant=tolerant, perf_case=perf_case)


def identities(cfg, raw):
    """Compare execution inputs separately from release rules, unused adapters and disabled drafts."""
    if cfg.get("version") != 2:
        # Old sites had no separate case catalog. Preserve their exact input identity.
        return {"configurationSha256": hashlib.sha256(raw).hexdigest()}
    selected = list(cfg["enabled_cases"])
    case_hashes, placements = {}, {}
    for name in selected:
        row = cfg["cases"].get(name)
        if row is None:
            case_hashes[name] = None
            continue
        profile = row["profile"]
        deployment_fields = {"npu_policy", "host_limits", "runtime", "image_recipe", "image", "expert_parallel",
                             "engine_options", "base_image", "kv_ns_ids", "data_parallel_size"}
        definition = {k: v for k, v in profile.items() if k not in deployment_fields}
        resolved = {}
        if name in cfg.get("declared_inputs", {}):
            resolved = {k: definition.pop(k) for k in PROFILE_INPUTS if k in definition}
            definition.update(cfg["declared_inputs"][name])
        case_hashes[name] = digest(definition)
        launch = {**cfg["defaults"], **row}
        spec = connector_adapters.artifact(profile)
        service = connector_adapters.for_case(profile).master
        placement = {k: launch.get(k) for k in (
            "model", "variant", "devices", "min_disk_gib", "min_free_hbm_mb", "shm_size",
            "card_model", "launch_env", "exclusive", *sorted(TIMINGS))}
        if resolved:
            placement["profileInputs"] = resolved
            placement["imageAlias"] = row["image"]
        if "card_family" in launch:
            placement["card_family"] = launch["card_family"]
        placement.update({k: launch[k] for k in npu_policy.HOST_LIMITS if k in launch})
        placement.update(image=cfg["images"].get(row["image"]), npuPolicy=profile.get("npu_policy"),
                         expertParallel=profile["expert_parallel"], engineOptions=profile.get("engine_options"))
        if profile.get("image_recipe"):
            placement["imageRecipe"] = profile["image_recipe"]
        for key in ("base_image", "kv_ns_ids", "data_parallel_size"):
            if key in profile:
                placement[key] = profile[key]
        if service:
            placement["service"] = row[service]
        if spec.interface:
            placement["interface"] = cfg.get("mooncake_sha")
        if spec.kind in cfg.get("artifacts", {}):
            placement["artifactPolicy"] = cfg["artifacts"][spec.kind]
        placements[name] = placement
    deployment = dict(environment=cfg["environment"], cases=placements,
                      build_wait_seconds=cfg["build_wait_seconds"], build_poll_seconds=cfg["build_poll_seconds"])
    for key in ("workspace", "execution_order", "profile_set"):
        if key in cfg:
            deployment[key] = cfg[key]
    if cfg.get("assignment", {}).get("station"):
        deployment["station"] = cfg["assignment"]["station"]
    keys = dict(caseDefinitionsSha256=digest(case_hashes), deploymentSha256=digest(deployment))
    return dict(**keys, configurationSha256=digest(dict(mode=execution_mode(cfg), enabledCases=selected, **keys)))


def configuration_digest(cfg, raw, policy=None):
    # Older callers supplied a release policy. Only the execution inputs affect compatibility.
    return identities(cfg, raw)["configurationSha256"]


def fingerprint(path):
    raw = path.read_bytes()
    return configuration_digest(load(path, raw), raw)


def verify_snapshot(folder, name, expected):
    """Validate the plan and any verifier bytes without importing or running case code."""
    if not isinstance(name, str) or not CASE_ID.fullmatch(name):
        raise ValueError("Invalid archived case ID")
    directory = beneath(beneath(folder, "plans"), name)
    frozen = beneath(directory, "case.json")
    if not frozen.is_file():
        raise ValueError("Missing archived case plan")
    profile = read(frozen)
    if profile.get("id") != name or digest(profile) != expected:
        raise ValueError("Case plan changed between selection and execution")
    if "verifier" in profile or "verifier_sha256" in profile:
        script = beneath(directory, "verify.py")
        if (profile.get("verifier") != "verify.py" or not script.is_file()
                or hashlib.sha256(script.read_bytes()).hexdigest() != profile.get("verifier_sha256")):
            raise ValueError("Archived verifier changed after selection")
    return profile


def stage(directory, cfg, name, profile):
    """Place the immutable per-case inputs outside the writable run directory."""
    directory.mkdir(parents=True, exist_ok=False)
    if "verifier" in profile:
        path = beneath(Path(cfg["test_root"]), profile["suite"], name, "verify.py")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != profile["verifier_sha256"]:
            raise ValueError("Verifier changed after suite planning")
        (directory / "verify.py").write_bytes(data)
    (directory / "case.json").write_text(json.dumps(profile, indent=2, ensure_ascii=False) + "\n",
                                         encoding="utf-8")
