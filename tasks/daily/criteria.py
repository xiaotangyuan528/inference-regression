"""Shared evidence contract for the probe and the host-side daily finalizer."""
EXTERNAL = "vllm:external_prefix_cache_hits_total"
PREFETCH = "sglang:prefetched_tokens_total"

# Each pair identifies mandatory write and readback evidence respectively.
RULES = {
    "TC-01": ({"ucm:save_bytes_total"}, {"ucm:ucm_hit_tokens_total", "ucm:load_bytes_total"}),
    "TC-02": ({"kvclient_write_observed", "layerwise_write_observed"},
              {"external_hit", "kvclient_load_observed", "layerwise_wait_completed"}),
    "TC-03": (set(), {EXTERNAL}),
    "TC-04": (set(), {PREFETCH}),
    "TC-05": (set(), set()),
}


def required_checks(case_id, phase):
    write = {"answer_correct", "no_cache_errors"}
    readback = write | {"written_objects_read"}
    if case_id != "TC-02":
        write.update(("connector_evidence", "new_fake_objects"))
        readback.add("connector_evidence")
    extra_write, extra_read = RULES[case_id]
    return {"write": write | extra_write, "readback": readback | extra_read}[phase]


def valid_report(data, case_id, phase):
    checks = data["checks"]
    if (data["case_id"] != case_id or not isinstance(checks, dict)
            or not required_checks(case_id, phase) <= checks.keys()
            or not all(value is True for value in checks.values())):
        return False
    counts = [data["checked"], data["passed"], data["failed"], data.get("skipped", 0)]
    return all(type(n) is int for n in counts) and counts == [len(checks), len(checks), 0, 0]
