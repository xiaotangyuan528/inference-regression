"""Opt-in GLM-5.2 reference bundle. Never used to select or approve an RC."""
from contextlib import closing
import json
import os
import re
import time

from cache_evidence import FileReads, MC_ERROR
from case_probe import cache_files

KV_VERSION = "86dc70ae1d1460e11d6b1449b4213ff28622f8cc"
OBJECT_BYTES = 7_237_632  # Only for this revision, TP8, C8 KV and BF16 Indexer.
ENDPOINT = "asu_info.1=protocol=TCP,local.comm_id=127.0.0.1,port=19001"
LAYOUT = f"""client.client_id=e2e-glm52-real
wait_timeout_ms=10000
client.use_batch_io_for_single_key=true
view.config_path=/probe/kv_client_view.conf
inference.engine=vllm_ascend
client.offset_alignment=512
transport.asu_ids=1
{ENDPOINT}
transport.provider_type=FAKE
transport.device_id=0
transport.sc=true
transport.fake_backend.path=/probe/fake-store
transport.fake_backend.latency_us=100
transport.fake_backend.worker_threads=8
transport.fake_backend.complete_immediately=false
model.name=glm-5.2
model.base_kvns=tenant-a
model.block_size=128
model.kv_dtype=c8
model.indexer_dtype=bf16
model.tp_size=8
model.pp_size=1
model.vllm.use_layerwise=true
model.vllm.hardware_profile=a2_a3
model.vllm.mtp_layers=0
model.vllm.bulk_coalesced_main_kv=false
model.vllm.main_kv_stride_split=false
"""

# All paths below are inside this ephemeral container. No host script is sourced.
START = r"""
set -eo pipefail
source /usr/local/Ascend/cann/set_env.sh
cd /probe
export VLLM_SERVER_DEV_MODE=1 VLLM_RPC_BASE_PATH=/probe/lookup
export LD_LIBRARY_PATH=/bundle/python/mooncake:$LD_LIBRARY_PATH
export PYTHONPATH=/bundle/python:$PYTHONPATH
export MC_EXTERNAL_STORE_BACKEND=kvclient
export MC_EXTERNAL_STORE_OPTIONS='{"config_path":"/probe/kvclient.conf"}'
export MOONCAKE_CONFIG_PATH=/probe/mooncake.json
export VLLM_ASCEND_KVPOOL_RANGE_DEBUG=1
python -c 'import mooncake.store as m; from pathlib import Path; assert Path(m.__file__).resolve().is_relative_to("/bundle/python"); print(m.MooncakeDistributedStore)'
/bundle/kv_ns_size_tool --config kvclient.conf | tee layout.log
grep -Fx 'tenant-a:__OBJECT_BYTES__' layout.log
/bundle/mooncake_master --rpc_address=127.0.0.1 --rpc_port="$1" --enable_http_metadata_server=true \
    --http_metadata_server_port="$2" --http_metadata_server_host=127.0.0.1 \
    --enable_metric_reporting=false >master.log 2>&1 &
master=$!
shift 2
python - "$master" <<'PY'
import json, os, socket, sys, time
cfg = json.load(open("mooncake.json"))
for address in [cfg["master_server_address"], cfg["metadata_server"].split("/")[2]]:
    for _ in range(60):
        os.kill(int(sys.argv[1]), 0)
        try:
            with socket.create_connection(("127.0.0.1", int(address.split(":")[1])), timeout=1):
                break
        except OSError:
            time.sleep(0.5)
    else:
        sys.exit("Mooncake Master not ready. See master.log")
PY
exec python -u /probe/vllm-entry.py "$@"
""".replace("__OBJECT_BYTES__", str(OBJECT_BYTES))


def validate_bundle(bundle):
    if any(ch in str(bundle)[len(bundle.drive):] for ch in ",:\n\r"):
        raise ValueError("运行包路径含不支持的字符")
    versions = {}
    for key in ("kvclient", "mooncake"):
        path = bundle / (key + "-commit.txt")
        value = path.read_text(encoding="ascii").strip()
        if not re.fullmatch(r"[0-9a-f]{40}", value):
            raise ValueError(f"{path.name} 需包含完整提交号")
        versions[key] = value
    if versions["kvclient"] != KV_VERSION:
        raise ValueError("此复现配置仅支持同事提供的 86dc70ae 运行包")
    for key in ("mooncake_master", "kv_ns_size_tool"):
        path = bundle / key
        if not path.is_file() or not os.access(path, os.X_OK) or bundle not in path.resolve().parents:
            raise ValueError(f"运行包内缺少可执行的 {key}")
    module = bundle / "python/mooncake"
    if not module.is_dir() or bundle not in module.resolve().parents:
        raise ValueError("缺少运行包的 python/mooncake 目录")
    return versions


def configure(bundle, work, rpc, metadata, entry):
    if any(ch in str(work)[len(work.drive):] for ch in ",:\n\r"):
        raise ValueError("本次输出目录含不支持的挂载路径字符")
    work.mkdir(mode=0o700)
    (work / "fake-store").mkdir()
    (work / "lookup").mkdir()
    config = dict(local_hostname="127.0.0.1", metadata_server=f"http://127.0.0.1:{metadata}/metadata",
                  global_segment_size=0, local_buffer_size=268435456, protocol="ascend", device_name="",
                  master_server_address=f"127.0.0.1:{rpc}", tenant_id="tenant-a")
    files = {"kv_client_view.conf": f"view_epoch=1\nview_id=1\nasu_ids=1\n{ENDPOINT}\n",
             "kvclient.conf": LAYOUT, "mooncake.json": json.dumps(config, indent=2),
             "vllm-entry.py": entry, "start.sh": START}
    for filename, data in files.items():
        (work / filename).write_bytes(data.encode("utf-8"))
    mount = ["--mount", f"type=bind,source={bundle},target=/bundle,readonly",
             "--mount", f"type=bind,source={work},target=/probe"]
    command = ["bash", "/probe/start.sh", str(rpc), str(metadata)]
    transfer = {"kv_connector": "AscendStoreConnector", "kv_role": "kv_both",
                "kv_connector_extra_config": {"use_layerwise": True, "discard_partial_chunks": True}}
    return mount, command, ["--kv-transfer-config", json.dumps(transfer)]


def check_cache(output, report, post, infer):
    """Check the current write and reset only the local cache. No engine restart."""
    cache = output / "reference/fake-store"
    log = output / "engine.log"
    report.update(phase="write", cacheTested=True, prefixReset=False)
    before = set(cache_files(cache))
    start = log.stat().st_size
    first = infer("first")
    report["firstAnswerCorrect"] = first
    for _ in range(45):
        files = sorted(set(cache_files(cache)) - before)
        if files and all((cache / name).stat().st_size == OBJECT_BYTES for name in files):
            break
        time.sleep(2)
    else:
        raise ValueError(f"未观察到本轮 {OBJECT_BYTES} 字节的完整 FAKE 对象")
    report.update(phase="reset", writtenObjects=files)
    print(f"已找到 {len(files)} 个 FAKE 对象，清空引擎本地前缀缓存后回读", flush=True)
    for _ in range(15):
        if post("/reset_prefix_cache", {}).get("success") is True:
            break
        time.sleep(2)
    else:
        raise ValueError("本机前缀缓存清理未成功")
    report.update(phase="readback", prefixReset=True)
    offset = log.stat().st_size
    with closing(FileReads(cache, files)) as watch:
        second = infer("second")
        report.update(secondAnswerCorrect=second, answerCorrect=first and second)
        report["readObjects"] = watch.collect()
    with log.open("rb") as stream:
        for attempt in range(6):
            # Docker may flush stdout after the HTTP response is delivered.
            stream.seek(offset)
            report["wireReads"] = sum(b"PR23_WIRE\tget\t" in line for line in stream)
            if report["wireReads"] or attempt == 5:
                break
            time.sleep(1)
        stream.seek(start)
        errors = any(MC_ERROR.search(line.decode("utf-8", errors="replace")) for line in stream)
    report["cacheErrors"] = errors
    if errors:
        raise ValueError("观察到 KV Client 读写错误")
    if not report["readObjects"] or not report["wireReads"]:
        raise ValueError("回读证据不全，需本轮 FAKE 文件读取事件和带观测代码的 PR23_WIRE get 日志")
    report["externalReadObserved"] = True
