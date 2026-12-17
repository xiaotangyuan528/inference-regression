"""Evidence contract shared by the Docker probe, host finalizer and release gate."""
import re

EXTERNAL = "vllm:external_prefix_cache_hits_total"
PREFETCH = "sglang:prefetched_tokens_total"


def native_layerwise(profile):
    return (profile["engine"] == "vllm_ascend" and profile["connector"] == "ucm"
            and profile["layerwise"] is True)


def adapter_checks(profile):
    # A suite may add assertions but cannot remove the evidence required by its adapter.
    write = {"answer_correct", "no_cache_errors"}
    readback = write | {"written_objects_read"}
    if native_layerwise(profile):
        write.update(("kvclient_write_observed", "layerwise_write_observed"))
        readback.update(("external_hit", "kvclient_load_observed", "layerwise_wait_completed"))
    else:
        write.update(("connector_evidence", "new_fake_objects"))
        readback.add("connector_evidence")
        if profile["engine"] == "vllm_ascend" and profile["connector"] == "ucm":
            write.add("ucm:save_bytes_total")
            readback.update(("ucm:ucm_hit_tokens_total", "ucm:load_bytes_total"))
        elif profile["connector"] == "mooncake":
            readback.add(EXTERNAL if profile["engine"] == "vllm_ascend" else PREFETCH)
    return {"write": write, "readback": readback}


def required_checks(case_id, phase, profile=None):
    if not profile or "acceptance" not in profile:
        from plans import definition
        profile = definition(case_id)
    if profile["id"] != case_id:
        raise ValueError("Case does not match the report contract")
    if phase == "verify" and profile.get("verifier_sha256"):
        return {"custom_assertion"}
    required = adapter_checks(profile)[phase] | set(profile["acceptance"][phase])
    return required | {"minimum:" + k for k in profile.get("minimum_deltas", {}).get(phase, {})}


def phases(profile):
    return ("write", "readback", "verify") if profile.get("verifier_sha256") else ("write", "readback")


def valid_report(data, case_id, phase, profile=None):
    checks = data["checks"]
    if (data["case_id"] != case_id or not isinstance(checks, dict)
            or not required_checks(case_id, phase, profile) <= checks.keys()
            or not all(value is True for value in checks.values())):
        return False
    if phase == "verify" and (data.get("verifierSha256") != profile["verifier_sha256"]
                              or not re.fullmatch("[a-f0-9]{64}", data["verifierSha256"])):
        return False
    counts = [data["checked"], data["passed"], data["failed"], data.get("skipped", 0)]
    return all(type(n) is int for n in counts) and counts == [len(checks), len(checks), 0, 0]
