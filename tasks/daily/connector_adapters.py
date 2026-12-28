"""Trusted Connector declarations and integration hooks for the supported engine pairs."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path

import artifact_specs


@dataclass(frozen=True)
class Connector:
    artifact: str
    modules: tuple
    # (engine, per-layer, transfer mode) -> required evidence and collector
    modes: dict
    master: str = ""


EXTERNAL = "vllm:external_prefix_cache_hits_total"
PREFETCH = "sglang:prefetched_tokens_total"
WRITE = ("ucm:save_bytes_total", "ucm:connector_save_kv_layer_duration_ms_count")
READ = ("ucm:ucm_hit_tokens_total", "ucm:load_bytes_total", "ucm:connector_wait_for_layer_load_duration_ms_count")


@dataclass(frozen=True)
class Evidence:
    collector: str
    write_metrics: tuple = ()
    read_metrics: tuple = ()
    backend: str = "native"
    write_signals: tuple = ()
    read_signals: tuple = ()

    def metrics(self, phase):
        signals, counters = ((self.write_signals, self.write_metrics) if phase == "write"
                             else (self.read_signals, self.read_metrics))
        if (len(signals) != len(counters) or len(set(signals)) != len(signals)
                or len(set(counters)) != len(counters)):
            raise ValueError("Invalid evidence mapping for " + self.collector)
        return dict(zip(signals, counters))


CONNECTORS = {
    "ucm": Connector(artifact_specs.WHEEL.kind, (), {
        ("vllm_ascend", False, None): Evidence("block", WRITE[:1], READ[:2],
            write_signals=("kvclient_write_observed",), read_signals=("external_hit", "kvclient_load_observed")),
        ("vllm_ascend", True, None): Evidence("native_layers", WRITE, READ,
            write_signals=("kvclient_write_observed", "layerwise_write_observed"),
            read_signals=("external_hit", "kvclient_load_observed", "layerwise_wait_completed")),
        ("sglang", True, "direct_batch_write_layer_load"): Evidence("direct"),
    }),
    "mooncake": Connector(artifact_specs.PLUGIN.kind, ("mooncake",), {
        ("vllm_ascend", True, None): Evidence("layer", read_metrics=(EXTERNAL,), backend="plugin",
            read_signals=("external_hit",)),
        ("vllm_ascend", True, "layerwise_ranges"): Evidence("ranges", read_metrics=(EXTERNAL,), backend="plugin",
            read_signals=("external_hit",)),
        ("sglang", False, "direct_prefetch"): Evidence("direct_prefetch", backend="plugin"),
        ("sglang", False, None): Evidence("hicache", read_metrics=(PREFETCH,), backend="plugin",
            read_signals=("external_prefetch_observed",)),
    }, master="mooncake"),
}
ARTIFACTS = {name: spec.artifact for name, spec in CONNECTORS.items()}


def for_case(case):
    return CONNECTORS[case["connector"]]


def artifact(case):
    return artifact_specs.get(for_case(case).artifact)


def input_artifact(kind):
    # Older launchers pass the connector ID instead of the artifact ID.
    return artifact_specs.get(ARTIFACTS.get(kind, kind or artifact_specs.WHEEL.kind))


def service_env(profile, row, env):
    env.pop("UCM_MOONCAKE_CONFIG", None)
    key = for_case(profile).master
    if key:
        env["UCM_MOONCAKE_CONFIG"] = row[key]


def contract(case):
    key = (case["engine"], case["layerwise"], case.get("transfer_mode"))
    evidence = for_case(case).modes.get(key)
    if evidence is None:
        raise ValueError(f"Unsupported {case['engine']} transfer mode for {case['connector']}")
    return evidence


def validate(case):
    proof = contract(case)
    if "kv_ns_ids" in case:
        ids = case["kv_ns_ids"]
        if (proof.collector != "block" or not isinstance(ids, dict) or set(ids) != {"fa", "wa"}
                or any(not isinstance(v, str) or not v.strip() or v.strip() != v for v in ids.values())
                or ids["fa"] == ids["wa"]):
            raise ValueError("FAWA requires distinct nonempty string kv_ns_ids for fa and wa")


def native_layerwise(profile):
    return contract(profile).collector == "native_layers"


def evidence_floor(profile):
    # A suite may add assertions but cannot remove the evidence required by its adapter.
    proof = contract(profile)
    result = {phase: set(proof.metrics(phase)) for phase in ("write", "readback")}
    if proof.collector == "direct_prefetch":
        result["readback"].add("external_prefetch_observed")
    if proof.collector != "native_layers":
        result["write"].update(("connector_evidence", "new_fake_objects"))
        result["readback"].add("connector_evidence")
    return result


def configure_mooncake(case, session, env):
    path = Path(env.get("UCM_MOONCAKE_CONFIG", "/etc/mooncake.json"))
    config = json.loads(path.read_text())
    if not config.get("master_server_address") or int(config.get("local_buffer_size", 0)) <= 0:
        raise ValueError("Mooncake requires master_server_address and positive local_buffer_size in bytes")
    if config.get("client_server_address") or config.get("enable_ssd_offload"):
        raise ValueError("FAKE verification requires in-process Mooncake with SSD offload disabled")
    plugin = Path(env["MC_EXTERNAL_STORE_PLUGIN"])
    if not plugin.is_absolute() or not plugin.is_file() or not plugin.stat().st_size:
        raise ValueError(f"Missing Mooncake KV Client plugin in download: {plugin}")
    config["global_segment_size"] = 0
    mc = session / "runtime" / "mooncake.json"
    mc.parent.mkdir(exist_ok=True)
    mc.write_text(json.dumps(config))
    view = session / "kv_client_view.conf"
    endpoint = "asu_info.1=protocol=TCP,local.comm_id=127.0.0.1,port=19001"
    view.write_text(f"view_epoch=1\nview_id=1\nasu_ids=1\n{endpoint}\n")
    sdk = session / "kvclient.conf"
    lines = [
        "client.client_id=mooncake-fake", "wait_timeout_ms=5000",
        "client.use_batch_io_for_single_key=true", f"view.config_path={view}",
        "inference.engine=" + case["engine"], "transport.asu_ids=1", endpoint,
        "transport.provider_type=FAKE", "transport.device_id=0", "transport.sc=true",
        f"transport.fake_backend.path={session / 'cache'}",
        "transport.fake_backend.latency_us=1000", "transport.fake_backend.worker_threads=8",
        "transport.fake_backend.complete_immediately=false",
    ]
    if case["engine"] == "sglang":
        lines.append("client.namespace_value_sizes=" + config.get("tenant_id", "default") + ":4096")
    else:
        if env.get("ASCEND_ENABLE_USE_FABRIC_MEM") == "1":
            raise ValueError("Independent Mooncake Transfer Engine required for buffer registration")
        env["ASCEND_GLOBAL_RESOURCE_CONFIG"] = env.get("ASCEND_GLOBAL_RESOURCE_CONFIG") or "{}"
    sdk.write_text("\n".join(lines) + "\n")
    env.update(MOONCAKE_CONFIG_PATH=str(mc), SGLANG_HICACHE_MOONCAKE_CONFIG_PATH=str(mc),
               MOONCAKE_GLOBAL_SEGMENT_SIZE="0", MOONCAKE_MASTER=config["master_server_address"],
               MC_EXTERNAL_STORE_PLUGIN=str(plugin),
               MC_EXTERNAL_STORE_OPTIONS=json.dumps({"config_path": str(sdk)}))
    (session / "plugin.sha256").write_text(hashlib.sha256(plugin.read_bytes()).hexdigest() + "  " + str(plugin))


def prepare(case, session, env):
    if case["connector"] == "mooncake":
        env["ENABLE_UCM_PATCH"] = "0"
        configure_mooncake(case, session, env)
    elif case["connector"] not in CONNECTORS:
        raise ValueError("Unregistered connector")


def vllm_transfer(case, session, transfer, env):
    collector = contract(case).collector
    if collector == "ranges":
        # v0.30 checks the original connector name while configuring hybrid KV.
        env["VLLM_ASCEND_KVPOOL_RANGE_DEBUG"] = "1"
    elif collector != "native_layers":
        env["DAILY_CONNECTOR_BACKEND"] = case["connector"]
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(Path(__file__).parent), env.get("PYTHONPATH")]))
        env["DAILY_IO_EVENTS"] = str(session / "callbacks.log")
    return transfer_arguments(case, transfer)


def direct_linker(case, extra):
    if contract(case).collector == "direct_prefetch":
        # The dynamic factory sets load_mode after construction. The Mooncake constructor
        # also needs the mode while building the worker that actually receives prefetches.
        return {"linker": "DailyMooncakeLinker", "linker_module_path": "daily_mooncake_linker",
                "load_mode": "prefetch", "prefetch_policy": "wait_complete",
                "linker_extra_config": {"load_mode": "prefetch"}}
    return {"linker": "DailyDirectLinker", "linker_module_path": "daily_direct_linker",
            "linker_extra_config": extra}


def transfer_options(case, transfer):
    """Typed transport settings shared by the argv renderer and the independent archive parser."""
    collector = contract(case).collector
    if collector in ("native_layers", "block", "layer", "ranges"):
        if collector in ("layer", "ranges"):
            extra = {"backend": "mooncake", "use_layerwise": True}
            if collector == "ranges":
                extra["load_async"] = False
            transfer = {"kv_connector": "AscendStoreConnector", "kv_role": "kv_both",
                        "kv_connector_extra_config": extra}
        if collector in ("layer", "block"):
            transfer = dict(transfer, kv_connector="DailyConnector", kv_connector_module_path="daily_connector")
        return {"--kv-transfer-config": transfer}
    if collector in ("direct", "direct_prefetch"):
        extra = {} if collector == "direct_prefetch" else transfer["kv_connector_extra_config"]
        return {"--enable-unified-cache-external-linker": None,
                "--unified-cache-external-linker-backend": "dynamic",
                "--unified-cache-external-linker-config": direct_linker(case, extra)}
    if collector == "hicache":
        return {"--enable-hierarchical-cache": None, "--hicache-mem-layout": "page_first",
                "--hicache-write-policy": "write_through", "--hicache-storage-prefetch-policy": "wait_complete",
                "--hicache-storage-backend": "mooncake"}
    raise ValueError("Unsupported transfer collector")


def transfer_arguments(case, transfer):
    args = []
    for flag, value in transfer_options(case, transfer).items():
        args.append(flag)
        if value is not None:
            args.append(json.dumps(value) if isinstance(value, dict) else value)
    return args


def sglang_transfer(case, session, transfer, env):
    if contract(case).collector in ("direct", "direct_prefetch"):
        env["ENABLE_UCM_PATCH"] = "0" if case["connector"] == "mooncake" else "1"
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(Path(__file__).resolve().parent), env.get("PYTHONPATH")]))
        env["DAILY_IO_EVENTS"] = str(session / "callbacks.log")
    return transfer_arguments(case, transfer)
