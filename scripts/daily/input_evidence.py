"""Reconcile the exact artifact consumed by one run with the batch and optional site policy."""
import re

import artifact_mirror
import input_policy
import nightly_contract
import nightly_wheel
import releases


def source(report, kind):
    if report.get("archiveVersion", 0) < 3:
        return report["source"]
    policy = report["artifactPolicies"][kind]
    origin = policy["source"]
    provider = input_policy.provider(report["artifactPolicies"])
    if provider != report["artifactProvider"]:
        raise ValueError("制品策略与批次渠道不符")
    if provider == "mixed" and "source" in report:
        raise ValueError("混合来源不能使用统一的源码标识")
    selected = report["sources"][kind]
    if provider != "mixed" and selected != report.get("source"):
        raise ValueError("同源候选包不一致")
    if origin in ("nightly", "release"):
        day = nightly_contract.business_date(report.get("selectionClock", {}).get("epoch", report["started"]))
        if report["businessDate"] != day or report["selection"] != dict(source=provider, businessDate=day):
            raise ValueError("业务日期与选包策略不一致")
    return selected


def verify_master(entry, policy):
    if policy.get("master") != "managed":
        if "master" in entry:
            raise ValueError("外部 Master 不应带有托管记录")
        return
    receipt = entry["master"]
    if (receipt["policy"] != "managed" or not re.fullmatch("[a-f0-9]{32}", receipt["owner"])
            or not re.fullmatch("[a-f0-9]{64}", receipt["container"])
            or type(receipt["port"]) is not int or not 0 < receipt["port"] < 65536
            or type(receipt["adminPort"]) is not int or not 0 < receipt["adminPort"] < 65536
            or receipt["adminPort"] == receipt["port"]
            or "cleanupError" in receipt or any(receipt.get(k) is not True for k in ("ready", "keptAlive", "removed"))):
        raise ValueError("托管 Master 启动、运行或释放证据不完整")


def verify(report, name, kind, *, cfg=None, env=None):
    item = report["candidates"][kind]
    repo = report["repositories"][kind]
    policy = (input_policy.resolve(kind, cfg, env) if cfg is not None
              else report.get("artifactPolicies", {}).get(kind, {"source": report.get("artifactProvider", "github")}))
    provider = policy["source"]
    current = report.get("archiveVersion", 0) >= 3
    if current:
        if policy != report["artifactPolicies"][kind] or report["artifacts"][name] != kind:
            raise ValueError("站点或用例制品策略与归档不符")
        if report["instances"][name]["artifact"] != kind:
            raise ValueError("执行实例引用了错误的制品")
        verify_master(report["cases"][name], policy)
    elif provider != report.get("artifactProvider", "github"):
        raise ValueError("历史制品渠道不匹配")
    if (item["source_sha"] != source(report, kind) or repo["status"] != "ready"
            or repo["version"] != item["version"] or repo["download"] != "verified"):
        raise ValueError("候选、源码和下载记录不匹配")
    if provider == "nightly":
        proof = item["nightly"]
        day = report["businessDate"] if current else nightly_contract.business_date(report["started"])
        environment = cfg.get("environment") if cfg is not None else report["environment"]
        if (kind != "wheel" or proof.get("business_date") != day or proof.get("environment") != environment
                or type(report.get("downloadTlsVerified")) is not bool
                or (not report["downloadTlsVerified"] and not nightly_wheel.pinned(proof["tag"], item["lock"]))
                or (not current and report["selection"] != dict(source="nightly", businessDate=day))):
            raise ValueError("Nightly 日期、机型或信任记录不一致")
        base = nightly_contract.base(proof["tag"])
    elif provider == "mirror":
        base = (artifact_mirror.base(artifact_mirror.configured(env), kind, item["version"])
                if cfg is not None else item["base"])
    else:
        if provider == "release":
            input_policy.verify_release(policy, item)
        base = releases.release_base(kind, item["version"])
    if (item["base"] != base or (cfg is not None and kind == "mooncake"
                                and item["mooncake_sha"] != cfg["mooncake_sha"])):
        raise ValueError("制品仓库或 Store 接口不一致")
    return item
