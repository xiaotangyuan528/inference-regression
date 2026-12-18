"""Trusted Connector declarations and integration hooks for the supported engine pairs."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path


@dataclass(frozen=True)
class Connector:
    artifact: str
    installer: str
    modules: tuple
    # engine -> (allowed layerwise flags, required transfer mode)
    modes: dict


CONNECTORS = {
    "ucm": Connector("wheel", "install.sh", (), {
        "vllm_ascend": ((False, True), None),
        "sglang": ((True,), "direct_batch_write_layer_load"),
    }),
    "mooncake": Connector("mooncake", "install-plugin.sh", ("mooncake",), {
        "vllm_ascend": ((True,), None),
        "sglang": ((False,), None),
    }),
}
ARTIFACTS = {name: spec.artifact for name, spec in CONNECTORS.items()}
INSTALLERS = {spec.artifact: spec.installer for spec in CONNECTORS.values()}


def validate(case):
    entry = CONNECTORS[case["connector"]]
    flags, transfer_mode = entry.modes.get(case["engine"], ((), None))
    if case["layerwise"] not in flags or case.get("transfer_mode") != transfer_mode:
        raise ValueError(f"Unsupported {case['engine']} transfer mode for {case['connector']}")


EXTERNAL = "vllm:external_prefix_cache_hits_total"
PREFETCH = "sglang:prefetched_tokens_total"


def native_layerwise(profile):
    return (profile["engine"] == "vllm_ascend" and profile["connector"] == "ucm"
            and profile["layerwise"] is True)


def evidence_floor(profile):
    # A suite may add assertions but cannot remove the evidence required by its adapter.
    write = set()
    readback = set()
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
    moon = case["connector"] == "mooncake"
    if moon:
        transfer = {"kv_connector": "AscendStoreConnector", "kv_role": "kv_both",
                    "kv_connector_extra_config": {"backend": "mooncake", "use_layerwise": case["layerwise"]}}
    if not native_layerwise(case):
        env["DAILY_CONNECTOR_BACKEND"] = case["connector"]
        transfer = dict(transfer, kv_connector="DailyConnector", kv_connector_module_path="daily_connector")
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(Path(__file__).parent), env.get("PYTHONPATH")]))
        env["DAILY_IO_EVENTS"] = str(session / "callbacks.log")
    return ["--kv-transfer-config", json.dumps(transfer)]


def sglang_transfer(case, session, transfer, env):
    args = []
    moon = case["connector"] == "mooncake"
    if not moon:
        if case.get("transfer_mode") != "direct_batch_write_layer_load":
            raise ValueError("Missing SGLang UCM Direct Linker profile")
        env["ENABLE_UCM_PATCH"] = "1"
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(Path(__file__).resolve().parent), env.get("PYTHONPATH")]))
        env["DAILY_IO_EVENTS"] = str(session / "callbacks.log")
        linker = {"linker": "DailyDirectLinker", "linker_module_path": "daily_direct_linker",
                  "linker_extra_config": transfer["kv_connector_extra_config"]}
        return args + ["--enable-unified-cache-external-linker",
                       "--unified-cache-external-linker-backend", "dynamic",
                       "--unified-cache-external-linker-config", json.dumps(linker)]
    args.extend(["--enable-hierarchical-cache", "--hicache-mem-layout", "page_first",
                 "--hicache-write-policy", "write_through", "--hicache-storage-prefetch-policy", "wait_complete",
                 "--hicache-storage-backend", "mooncake"])
    return args
