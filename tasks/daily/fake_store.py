"""Generate the FAKE store configuration shared by startup and restart."""
import json
import os
from pathlib import Path
import socket
import sys


def check_store(store):
    if (store.get("store_pipeline"), store.get("asu_mode"),
            store.get("asu_trans_provider_backend")) != ("ASU", "client", "fake"):
        raise ValueError("Expected an ASU client with FAKE backend")
    if "kv_ns_ids" in store:
        # UCM ResolveNamespace treats the namespace as a string, unlike asu_ids.
        value = store["kv_ns_ids"]
        if isinstance(value, str) and value.strip():
            return
        if isinstance(value, dict) and value and all(
                isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
                for k, v in value.items()):
            return
        raise ValueError('kv_ns_ids 必须是非空字符串（例如 "100"）或字符串映射，不能使用数字或列表')


def transfer_config(target):
    return {"kv_connector": "UCMConnector", "kv_connector_module_path": "ucm.integration.vllm.ucm_connector",
            "kv_role": "kv_both", "kv_connector_extra_config": {"UCM_CONFIG_FILE": str(target)}}


def prepare(source, target, profile, cache_dir):
    import yaml
    cfg = yaml.safe_load(Path(source).read_text(encoding="utf-8"))
    connector, = cfg["ucm_connectors"]
    store = connector["ucm_connector_config"]
    if profile:
        case = json.loads(Path(profile).read_text(encoding="utf-8"))
        cfg["use_layerwise"] = case["layerwise"]
        if "kv_ns_ids" in case:
            from connector_adapters import validate
            validate(case)
            store["kv_ns_ids"] = case["kv_ns_ids"]
        if case.get("transfer_mode") == "direct_batch_write_layer_load":
            store["storage_backends"] = str(Path(target).parent / "direct-storage")
    check_store(store)
    store["asu_fake_backend_path"] = cache_dir
    store["asu_fake_backend_complete_immediately"] = False
    Path(target).write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return transfer_config(target)


def main(source, target, port, profile):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", int(port)))
    if os.environ.get("UCM_ARTIFACT_KIND") == "mooncake":
        print("{}")
        return
    try:
        print(json.dumps(prepare(source, target, profile, os.environ["UCM_FAKE_CACHE_DIR"])))
    except ValueError as error:
        raise SystemExit(f"{source}: {error}") from error


if __name__ == "__main__":
    main(*sys.argv[1:])
