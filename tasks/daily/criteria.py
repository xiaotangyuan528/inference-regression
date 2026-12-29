"""Evidence contract shared by the Docker probe, host finalizer and release gate."""
import re

from connector_adapters import EXTERNAL, PREFETCH, contract, evidence_floor, native_layerwise
from scenarios import invocation, report_phases, verb

COMMON = {"write": {"answer_correct", "no_cache_errors"},
          "readback": {"answer_correct", "no_cache_errors", "written_objects_read"}}


def adapter_checks(profile):
    # Global proof, connector IO floors and additional per-case assertions are cumulative.
    return {phase: COMMON[phase] | checks for phase, checks in evidence_floor(profile).items()}


def required_checks(case_id, phase, profile=None):
    if not profile or "acceptance" not in profile:
        from plans import definition
        profile = definition(case_id)
    if profile["id"] != case_id:
        raise ValueError("Case does not match the report contract")
    phase = verb(phase)
    if phase in ("perf_seed", "perf_measure") and "performance" in profile:
        from perf_plan import CHECKS
        return CHECKS[phase]
    if phase == "request":
        return {"answer_correct"}
    if phase == "verify" and profile.get("verifier_sha256"):
        return {"custom_assertion"}
    required = adapter_checks(profile)[phase]
    configured = set(profile["acceptance"][phase])
    # A pre-migration frozen report may use raw names. Accept only a complete, known mapping.
    proof = contract(profile)
    metrics = proof.metrics(phase)
    if proof.collector != "native_layers" and metrics and set(metrics.values()) <= configured:
        required = (required - set(metrics)) | set(metrics.values())
    required |= configured
    return required | {"minimum:" + k for k in profile.get("minimum_deltas", {}).get(phase, {})}


def phases(profile):
    return report_phases(profile)


def valid_report(data, case_id, phase, profile=None):
    if profile and phase != "verify":
        prompt = {} if verb(phase) in ("perf_seed", "perf_measure") else profile.get("prompt", {})
        if "questions" in prompt and data.get("sampleIds") != [q["id"] for q in prompt["questions"]]:
            return False
        if "id" in prompt and data.get("sampleId") != prompt["id"]:
            return False
        if (profile.get("report_version") == 2 or "stepId" in data or verb(phase) != phase or phase == "request"
                or {"id", "questions", "rule"} & prompt.keys()):
            if data.get("stepId") != phase:
                return False
            if verb(phase) == "readback" and data.get("writeStep") != invocation(profile, phase).writer:
                return False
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
