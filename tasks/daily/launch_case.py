"""Build one engine invocation inside the daily Docker runtime."""
import hashlib
import json
import os
import sys
from pathlib import Path

from case_config import engine_args
from criteria import native_layerwise
import npu_policy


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


def command(case, session, port, transfer, env):
    moon = case["connector"] == "mooncake"
    if moon:
        env["ENABLE_UCM_PATCH"] = "0"
        configure_mooncake(case, session, env)
    address = ["--host", "127.0.0.1", "--port", port]
    if case["engine"] == "vllm_ascend":
        if moon:
            transfer = {"kv_connector": "AscendStoreConnector", "kv_role": "kv_both",
                        "kv_connector_extra_config": {"backend": "mooncake", "use_layerwise": case["layerwise"]}}
        if not native_layerwise(case):
            env["DAILY_CONNECTOR_BACKEND"] = case["connector"]
            transfer = dict(transfer, kv_connector="DailyConnector", kv_connector_module_path="daily_connector")
            env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(Path(__file__).parent), env.get("PYTHONPATH")]))
            env["DAILY_IO_EVENTS"] = str(session / "callbacks.log")
        return ["vllm", "serve", case["model_path"], *address, "--kv-transfer-config",
                json.dumps(transfer), *engine_args(case)]
    args = [
        sys.executable, "-m", "sglang.launch_server", "--model-path", case["model_path"],
        *address, "--served-model-name", case["model"], "--device", "npu",
        "--tp-size", str(case["tensor_parallel_size"]), "--context-length", str(case["max_model_len"]),
        "--enable-metrics",
        *npu_policy.arguments(case),
    ]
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


if __name__ == "__main__":
    profile, folder, port, transfer, phase = sys.argv[1:]
    session = Path(folder)
    args = command(json.loads(Path(profile).read_text()), session, port, json.loads(transfer), os.environ)
    (session / f"{phase}-argv.json").write_text(json.dumps(args, indent=2))
    os.execvp(args[0], args)
