"""Resolve a case's trusted input policy without fetching or starting any service."""
import re

import artifact_mirror
import artifact_specs
import matrix
import nightly_wheel
import plans


def pinned_plugin(cfg):
    kind = artifact_specs.PLUGIN.kind
    pins = plans.read(plans.ROOT / "config/trial-candidates.json")
    pin = pins[kind]
    if (not re.fullmatch(r"\d+\.\d+\.\d+rc\d+", pin["version"])
            or not re.fullmatch("[0-9a-f]{64}", pin["manifest_sha256"])
            or not re.fullmatch("[0-9a-f]{40}", pins["source_sha"])
            or not re.fullmatch("[0-9a-f]{40}", pin["store_sha"])
            or cfg.get("mooncake_sha") != pin["store_sha"]):
        raise ValueError("Mooncake 插件与指定 Store 接口不一致，请核对 config/trial-candidates.json")
    return dict(version=pin["version"], source_sha=pins["source_sha"],
                manifest_sha256=pin["manifest_sha256"], store_sha=pin["store_sha"])


def nightly(cfg, env, options=None):
    if options and (options.local or options.version):
        return False
    wheel = cfg.get("artifacts", {}).get("wheel")
    # Only the consumer of the Wheel validates its channel. Do not stop an independently pinned plugin.
    return env.get(nightly_wheel.CHANNEL) == "nightly" or (isinstance(wheel, dict) and wheel.get("source") == "nightly")


def resolve(kind, cfg, env, options=None):
    spec = artifact_specs.get(kind)
    configured = cfg.get("artifacts", {}).get(kind, {})
    plans.keys(configured, {"source", "version"} | ({"master"} if spec.interface else set()), "artifacts." + kind)
    strategy = configured.get("source")
    version = configured.get("version")
    tracking = nightly(cfg, env, options)
    if spec is artifact_specs.WHEEL and not (options and (options.version or options.local)):
        nightly_wheel.enabled(env)
    if options and (options.version or options.local):
        provider = "local" if options.local else "mirror" if artifact_mirror.configured(env) else "github"
        policy = dict(source=provider, version=options.version or "local")
    elif kind == artifact_specs.WHEEL.kind and tracking:
        if (strategy is not None and strategy != "nightly") or version not in (None, "latest"):
            raise ValueError("Nightly Wheel 只支持当天 latest，不能回退或指定版本")
        nightly_wheel.check_policy(env, cfg.get("environment"))
        policy = dict(source="nightly", version="latest")
    elif kind == artifact_specs.PLUGIN.kind and (tracking or strategy == "release"):
        pin = pinned_plugin(cfg)
        if ((strategy is not None and strategy != "release") or version not in (None, pin["version"])
                or env.get("UCM_CANDIDATE_MIRROR") or env.get("UCM_DAILY_INSECURE_DOWNLOADS", "0") != "0"
                or env.get(spec.pin, pin["manifest_sha256"]) != pin["manifest_sha256"]):
            raise ValueError("Mooncake 仅允许已核对的固定 Release、Store 接口和可信 HTTPS")
        policy = dict(source="release", **pin)
    else:
        if strategy not in (None, "candidate") or version not in (None, "latest"):
            raise ValueError(f"不支持的 artifacts.{kind} 来源或版本")
        policy = dict(source="mirror" if artifact_mirror.configured(env) else "github", version="latest")
    if spec.interface:
        explicit = any(row.get("site_master") for row in cfg.get("cases", {}).values() if isinstance(row, dict))
        default = "managed" if policy["source"] == "release" and not explicit and cfg.get("version") == 2 else "external"
        policy["master"] = configured.get("master", default)
        if policy["master"] not in ("managed", "external"):
            raise ValueError("master 仅支持 managed 或 external")
    return policy


def validate(cfg, env):
    """For installation and scheduling only. At runtime each consumer resolves inside its failure boundary."""
    policies = {}
    for name in matrix.enabled_cases(cfg):
        if name not in cfg["cases"]:
            raise ValueError(f"{name} {cfg.get('errors', {}).get(name, '缺少用例配置')}")
        kind = matrix.artifact(name, cfg["cases"][name])
        if kind not in policies:
            policies[kind] = resolve(kind, cfg, env)
    if not policies:
        raise ValueError("未指派可执行用例")
    return policies


def provider(policies):
    providers = {policy["source"] for policy in policies.values()}
    return next(iter(providers)) if len(providers) == 1 else "mixed"


def verify_release(policy, item):
    if (item.get("source_sha") != policy["source_sha"] or item.get("version") != policy["version"]
            or item.get("mooncake_sha") != policy["store_sha"] or item.get("lock") != policy["manifest_sha256"]):
        raise ValueError("Mooncake Release 与锁定的插件清单、源码或 Store 接口不一致")
