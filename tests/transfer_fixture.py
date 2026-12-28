"""Request-scoped v2 evidence for offline host and archive tests."""
import json

import cache_evidence
import connector_adapters
import fake_store
import mooncake_fixture


def transfer_args(profile, output, phase="write-engine"):
    path = output / (f"{phase}-ucm.yaml" if "kv_ns_ids" in profile else "ucm.yaml")
    return connector_adapters.transfer_arguments(profile, fake_store.transfer_config(path))


def snapshots(folder, profile, phase, checks, value=3):
    proof = connector_adapters.contract(profile)
    writing = phase == "write"
    metrics = {name: value for name in proof.metrics(phase).values()}
    objects = ["cached.bin"]
    events = []
    io = {"objects": objects}
    if proof.collector == "ranges":
        raw = mooncake_fixture.ranges(writing).encode()
        (folder.parent / (phase + "-engine.log")).write_bytes(raw)
        events = cache_evidence.range_events(raw.decode())
        io["engine_log_span"] = [0, len(raw)]
    elif proof.collector == "direct":
        events = ["direct-save"] if writing else [
            f"direct-load:{rank}:2:{layer}" for rank in range(profile["tensor_parallel_size"]) for layer in range(2)]
    elif proof.collector in ("direct_prefetch", "block", "layer"):
        kind = "prefetch" if proof.collector == "direct_prefetch" else proof.collector
        events = [kind + ("-save" if writing else "-load")]
    (folder / "io.json").write_text(json.dumps(dict(io, callbacks=events)))
    (folder / "observations.json").write_text(json.dumps(dict(checks=checks, metrics=metrics, missing_evidence=[])))
    for label, delta in (("before", 0), ("after", value)):
        (folder / f"files-{label}.json").write_text(json.dumps([] if writing and label == "before" else objects))
        (folder / f"metrics-{label}.txt").write_text("".join(f"{key} {delta}\n" for key in metrics))
