# vLLM-Ascend 通过 UCM 和 KV Client NIDS 访问真实盘框

2026-12-28 核对 · [每日看护](daily-harness-design.md) · [Wheel 与 HCCP 方案](kvclient-wheel-backends.md)

**建议先用单卡验证盘框读写，再独立验证 TC-02 的八卡逐层回读。** UCM 有一个分支实现了 NIDS 后端。在 A5 上使用它还需配套的客户端、存储服务、NPU 到 DPU 的连接及可用的推理环境。当前正式看护仍使用 FAKE。

本文整理自 2026-12-20 更新的《vLLM-UCM-ASUStore-KVClient-NIDS 推理跑通流程》。原记录使用 MiniMax-M2.5 W8A8 QuaRot、TP8、DP1、逐层缓存，给出了两次请求的检查方法。原记录未附可复核的源码提交、A5 机型信息或重启回读报告。下文用 [UCM 的 NIDS 分支固定提交][nids] 核对接口，原记录实际使用的版本待确认。

## 1. 哪些用例能复用

| 当前 A5 用例 | 与原流程的交集 | 还要单独验证什么 |
| --- | --- | --- |
| [TC-02](../testcases/kvclient/TC-02/case.yaml) | vLLM-Ascend、UCM、MiniMax、W8A8、TP8、逐层读写 | 现场是 **M2.7**。先确认分支与现有模型、镜像和算子兼容，再验证逐层写入、重启加载和等待完成 |
| [TC-01](../testcases/kvclient/TC-01/case.yaml) | 同用 vLLM-Ascend 和 UCM | DeepSeek-V4.1-Flash 使用整块读写。核实缓存布局、并行方式、命名空间与本轮数据回读 |
| [TC-03](../testcases/kvclient/TC-03/case.yaml)、[TC-04](../testcases/kvclient/TC-04/case.yaml) | 都使用 KV Client | 两者经 Mooncake 插件接入。需单独核对插件所链接的 SDK、后端选择和缓冲区注册，分别验收逐层和预取路径。这里的 ASUStore YAML 不会配置插件 |

[TC-05](../testcases/kvclient/TC-05/case.yaml) 使用 SGLang 的另一条接入路径，未列入 [A5 正式清单](../config/sites/a5-daily.json)。本流程不提供该路径的昇腾适配证据。

### 先向盘框侧确认接口

盘框型号和 A5 机型不足以选定后端。先问现场提供的是哪种客户端或服务协议，再决定用哪个工具。

| 现场提供的接口或依赖 | 本次优先验证 | 工具与配置 |
| --- | --- | --- |
| 带 NIDS KV C ABI 的 `librdma.so`、DPU 端点、NIDS 主配置 | 本文第 2 至 5 节的 NIDS 分支 | `kvcTestTool` 的 `client.backend=nids`，推理 YAML 的 `asu_backend: nids` |
| ASU KV 服务支持 HCOMM UBG 或 UBC_CTP，具备匹配的 CANN、HCOMM、HIXL | [当前 develop 的 AICPU 方案](#6-如果现场提供的是-asu-服务) | `kv-test` 的 `transport.provider_type=AICPU`，推理 YAML 的 `asu_trans_provider_backend: aicpu` |
| 匹配的 AIV/UMC 服务、`libumc.a` 及运行时依赖 | 核对 [AIV 构建条件][provider]和 [AIV 配置][aiv] | 编译 `BUILD_KV_CLIENT_PROVIDER_AIV=ON`，选择 `AIV` 或 YAML 的 `aiv` |

补充资料中的 `nids_aiv_ub` 项目名不能用来判定启用了 KV Client 的 `nids` 后端。CUDA/GIDS 拓扑和 DeepSeek V4 的 vLLM 启动示例也不能证明 A5、DeepSeek V4.1 或 SGLang 已通过真实盘框验证。

### 后端选在哪一层

```text
vLLM-Ascend → UCMConnector → UcmPipelineStore → ASUStore → KV Client
  ├─ asu_backend=asu（默认） → transport → FAKE / AICPU / AIV（取决于构建）
  └─ asu_backend=nids       → KvClientNidsImpl → librdma.so → RDMA → DPU / 盘框
```

两条路径都使用 `store_pipeline: ASU` 和 `asu_mode: client`。[流水线][pipeline] 加载 `libasustore.so`。[ASUStore 创建客户端][client] 时，NIDS 分支跳过 ASU transport 配置，转由 [NIDS 客户端][init] 加载运行库。把 `asu_trans_provider_backend` 改成 `nids` 或把 FAKE 文件目录指到挂载盘，都无法验证这条链路。

| 版本 | 核对结果 |
| --- | --- |
| UCM `feature_nids_kvclient_1230_delivery`，`bbe649de485b6bda240d3a250b845eb902c78692` | [CMake 默认开启][build] `BUILD_KV_CLIENT_NIDS`，可与 FAKE 一起编入。[关闭开关][buildsrc]会排除 NIDS 源文件。运行时仍须明确选 NIDS 并提供库和配置 |
| 12 月 28 日 A5 [Nightly 构建][wheel]，UCM `develop` 的 `918769fdac873e0a9e289afa08d510d44660b0e3` | [此版本的构建选项][devcm]没有上述开关，[ASUStore][devstore] 没有 `asu_backend=nids` 入口。当天 Wheel 不能靠改 YAML 切换 |
| [Mooncake 插件 0.1.0rc4][mc]，SDK `9ab97778d52d349bc8d257a4ab346fe7ebd91959` | 单独构建的 FAKE 插件。[该 SDK][mcsdk] 与上面的 NIDS 分支不同，更换 UCM Wheel 不会更换插件 |

NIDS 可以独立联调，无需先等 HCCP KV-over-RoCE 合入。正式出包仍按[已有决定](kvclient-wheel-backends.md)执行。不要把试验分支的动态库覆盖到 Nightly 包中。

## 2. 先准备隔离的联调环境

1. **软件配套。** 取得适用于目标机型、架构、驱动和 CANN 的 NIDS 发布件或源码版本，核对 [KV C ABI][abi]、依赖和摘要。原记录使用 Python 3.11 和 CANN 9.0.0。A5 [构建目标](../config/nightly-wheel.json)为 CANN 9.1.0，当日 Wheel 使用 CPython 3.12，需重新核对二进制兼容性。
2. **网络与设备。** 确认容器可见的 ACL 逻辑卡号、对应本端 RDMA 网卡、目标 DPU、协商方式与端口。逐个核对 worker 使用的设备。宿主机管理端口连通不能证明 NPU 数据通路正常。
3. **数据隔离。** 向存储侧取得专用测试命名空间的名字、数值 ID、授权、允许的对象大小及回收方式。每批使用新键或新前缀，同一批写入和回读保持一致。没有可写的测试空间时，止于配置检查和现场允许的建链。

下文路径均指隔离测试容器内部。`UCM_SRC` 指向固定提交的干净源码目录，`NIDS_SRC` 指向配套客户端源码，`CONF` 指向只读站点配置目录（下例为 `/etc/nids`），`RUN` 指向本轮新建的私有可写目录。所有目录变量使用绝对路径。站点文件、内网地址、凭据及未脱敏日志不入库。

### NIDS 客户端与站点文件

原记录在 NIDS 源码根目录执行 `bash scripts/build.sh --clean --with-agent`。仅在独立构建副本使用 `--clean`。使用预编译交付件可跳过构建。核对 `librdma.so`、发送和等待算子 `librdma_kv_send_kernel.so`、`librdma_kv_wait_kernel.so` 及其依赖。无 Agent 时可省略 `--with-agent` 和对应配置项。具体打包方式以配套 NIDS 版本为准。

| 文件 | 由谁读取 | 现场填写与核对 |
| --- | --- | --- |
| `rdma_endpoint.cfg` | NIDS | 原记录用 `oob_transport=rasocket`。每条 `dpu_config[逻辑卡号]` 关联 DPU 编号、本端地址、对端地址及端口。每卡可有多条，八卡映射须完整 |
| `rdma_example.cfg` | NIDS | 核对 `kvnsid`、单批及在途上限、内存注册、超时与重连。使用完整模板，按服务侧能力设置 |
| `agent.cfg` | NIDS，可选 | 站点提供监视器地址和身份凭据。启用动态视图时按实际 OSDMap 核对 peer，endpoint 仍负责本地设备与链路映射 |
| `kv_client.conf` | 独立的 kvcTestTool | 显式选择 `client.backend=nids`，指向 NIDS 库、配置、单卡和测试命名空间 |
| `ucm-nids.yaml`、可选的 `kvclient-nids.conf` | 推理进程 | 由 UCM 传递参数。多卡进程不能照抄单卡工具的固定 `nids.device_id` |

在隔离的测试终端加载镜像配套的 CANN 环境。原记录的 Agent 依赖 `liblog_shim.so` 提供 `g_current_log_level`，按需在测试进程中加载已核验的库。使用发布件时替换成实际目录。

```bash
export LD_LIBRARY_PATH="$NIDS_SRC/build:$NIDS_SRC/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
# 仅在配套 Agent 需要该符号且已核验该库时取消下一行注释
# export LD_PRELOAD="$NIDS_SRC/lib/liblog_shim.so${LD_PRELOAD:+:$LD_PRELOAD}"
```

## 3. 先在单卡上验证建链，再验证读写

用 [kvcTestTool][tool] 单独验证 KV Client 到盘框的链路，不加载模型。工具会占用指定 NPU，先确认它空闲。该分支的 [kv-test 入口][testentry]固定创建 ASU transport 客户端，不能用它证明 NIDS 接通。

```bash
cd "$UCM_SRC/kv_semantics/kvc_test_tool" || exit 1
bash scripts/build-kv-link.sh --mode npu
```

[构建脚本][toolbuild]同批编入 FAKE 和 NIDS，并开启 NPU 缓冲区支持。以仓库中的 [NPU 测试模板][testconf] 和 [客户端模板][clientconf] 为底稿，在站点准备以下三个文件。模板中的路径、卡号和命名空间都要核实。

- `connect.conf` 使用 `onlyconnect=on`、`buffertype=npu`、`deviceid=0`。示例的 0 代表本次分配的逻辑卡，修改时同步更新 `nids.device_id`。
- `io.conf` 从同一模板生成，设置 `onlyconnect=off`、`testmode=2`、`loop=1`、`runtime=0`、`perf=off`、`numjobs=1`。日志目录指向本轮可写目录。检查 CPU 绑核范围和显存预算。
- `kv_client.conf` 供两步共用。下列路径仅作示例，先将尖括号字段换成实际数值。未启用 Agent 时删去对应行。

```ini
client.client_id=kvclient-nids-smoke
client.backend=nids
wait_timeout_ms=5000
nids.library_path=/opt/nids/build/librdma.so
nids.main_config_path=/etc/nids/rdma_example.cfg
nids.endpoint_config_path=/etc/nids/rdma_endpoint.cfg
nids.agent_config_path=/etc/nids/agent.cfg
nids.device_id=0
nids.kv_ns_id=<KV_NS_ID>
```

**第一步，建链和注册显存。**

```bash
./build/kvcTestTool "$CONF/connect.conf" "$CONF/kv_client.conf"
```

核对 `KVClient[NIDS] initialized` 中的实际库路径及设备、DPU 建链、`type=device` 内存注册和 `connection established`。该模式会等待 Ctrl+C，正常退出后再跑下一步。它不发送业务数据。[注册接口][mr]要求使用 DEVICE 内存，地址和区域长度非零且按 512 字节对齐。

**第二步，向专用测试空间写入一个新键，确认存在并读回。** 上游 [演示输入][demo] 含删除命令。不要对共享盘框直接运行该文件。下面使用本站批准的命名空间名 `NS_NAME` 和本轮新分配的正十进制键 `TEST_KEY`，示例长度 512 字节，需在服务端允许范围内。

```bash
(
  set -eu
  umask 077
  : "${RUN:?}" "${CONF:?}" "${NS_NAME:?}" "${TEST_KEY:?}"
  [[ "$NS_NAME" =~ ^[a-zA-Z_][a-zA-Z0-9_.-]*$ && "$TEST_KEY" =~ ^[1-9][0-9]{0,17}$ ]] || exit 2
  printf 'put %s %s 0 512 probe-%s\n' "$NS_NAME" "$TEST_KEY" "$TEST_KEY" > "$RUN/put.txt"
  printf 'exist %s %s\nget %s %s 0 512\n' "$NS_NAME" "$TEST_KEY" "$NS_NAME" "$TEST_KEY" > "$RUN/read.txt"
  ./build/kvcTestTool "$CONF/io.conf" "$CONF/kv_client.conf" "$RUN/put.txt"
)
```

先查 PUT 已完成且无失败，再用同一目录和配置执行下一条。分两次启动可避免查询抢在异步写入完成之前执行。

```bash
./build/kvcTestTool "$CONF/io.conf" "$CONF/kv_client.conf" "$RUN/read.txt"
```

要求两次 I/O 运行均有 `Test Completed Successfully`，且逐项确认 PUT 完成、EXIST 为真、GET 成功、读回内容与 `probe-<本轮键>` 一致。核对任务数、异常、未命中和盘框侧操作记录。[工具被中断时也可能返回 0][toolexit]，不能只看退出码。

**工具和推理的命名空间要分别核对。** 上例按[输入格式][input]使用非纯数字的名字。工具请求带名称时，[客户端由名称计算 ID][resolve]。[纯数字输入][ninput]需先通过 `ns_id_to_name` 置换。只改 `nids.kv_ns_id` 不保证写到目标空间。ASUStore [提交时传入空名称][submit]，使用配置的数值 ID。请让存储侧确认名字、派生 ID、`kvnsid` 和 YAML 中的 `kv_ns_ids` 对应同一测试空间。工具键和推理产生的缓存键各自验收。

## 4. 通过后再接 vLLM-Ascend

### 4.1 构建并核对 UCM

在独立的编译环境使用已核对的源码与目标镜像依赖。以下为原流程的开发安装方式，不能在正式看护容器里替换当批 Wheel。

```bash
(
  set -eu
  cd "$UCM_SRC"
  test "$(git rev-parse HEAD)" = bbe649de485b6bda240d3a250b845eb902c78692
  export PLATFORM=ascend BUILD_UCM_ASU=1
  python3 -m pip install -v -e . --no-build-isolation
  ls -l ucm/store/asu/libasustore.so ucm/store/asu/libkv_client.so
)
```

核对构建日志或 CMake 缓存中的 `RUNTIME_ENVIRONMENT=ascend`、`BUILD_UCM_ASU=ON` 和 `BUILD_KV_CLIENT_NIDS=ON`。[setup.py][setup] 和 [KV 运行时][runtime] 对平台名的处理不同，不要凭机型把这里的 `ascend` 改为 `ascend-a5`。检查实际导入的 UCM 和运行时加载的 SDK，避免误用原有安装。单卡工具的构建结果不能证明推理进程也装对了库。

### 4.2 配置 ASUStore

以下是单命名空间、逐层缓存的 `ucm-nids.yaml` 模板。将 `<KV_NS_ID>` 替换为已核准的**数值**，调整为容器实际可读的路径。不使用 Agent 时删除注释所示的整行配置。

```yaml
ucm_connectors:
  - ucm_connector_name: UcmPipelineStore
    ucm_connector_config:
      store_pipeline: ASU
      asu_mode: client
      asu_backend: nids
      asu_nids_library_path: /opt/nids/build/librdma.so
      asu_nids_main_config_path: /etc/nids/rdma_example.cfg
      asu_nids_endpoint_config_path: /etc/nids/rdma_endpoint.cfg
      asu_nids_agent_config_path: /etc/nids/agent.cfg  # 仅 Agent 模式
      asu_client_id: ucm-vllm-nids
      kv_ns_ids: [<KV_NS_ID>]
      asu_wait_timeout_ms: 8000
      asu_query_timeout_ms: 500
      asu_client_max_inflight_tasks: 1024
      asu_use_batch_io_for_single_key: true
enable_event_sync: true
use_layerwise: true
persist_token_threshold: 0
```

- **显式提供库路径。** [上游 YAML][yamlex]把库路径写成注释，但这个提交的 [ASUStore 参数检查][check]要求 `asu_backend=nids` 时提供非空 `asu_nids_library_path`。底层加载器另有候选路径，启动后还要比对[实际加载的库和 ABI][loader]，排除同名库或测试替身。
- **尽量只维护一个配置来源。** 上例不需要额外的客户端文件。若沿用原记录，在 `ucm_connector_config` 中添加 `asu_config_path: /etc/nids/kvclient-nids.conf`。该文件至少明确写 `client.backend=nids`。加载时会[重置客户端配置][cfg]，随后 [ASUStore 只补齐缺失的 NIDS 属性][merge]。客户端文件里已有的设备号、路径与命名空间会优先，避免多处冲突。
- **命名空间类型有版本差异。** NIDS 分支读取[数值列表][ns]，涉及 FA/WA 两类缓存时，`_fawa_wa` [取第二个 ID][fawa]。当天 `develop` 则要求[字符串或字符串映射][devns]。不要直接复用 FAKE 模板，也不要一律配置两项。

### 4.3 以相同请求验证首次写入和重启回读

下面是原记录中 MiniMax-M2.5 八卡示例的连接参数演示。设置 `MODEL` 为已验证的模型目录，选择可用的回环端口，在同一测试环境使用配套的 CANN、vLLM-Ascend 与 NIDS 库。先按站点拓扑配置八卡可见性、HCCL 与网络接口。原记录的网卡、并行调优和上下文长度不通用。验证 TC-02 时保留它已核准的引擎参数、模型和数据集。

```bash
(
  set -eu
  : "${CONF:?}" "${MODEL:?}" "${RUN:?}"
  export ENABLE_UCM_PATCH=1
  export UCM_LOG_PATH="$RUN/ucm-log"
  export SERVED_MODEL=kv-nids-probe
  transfer=$(python3 - "$CONF/ucm-nids.yaml" <<'PY'
import json, sys
print(json.dumps({
    "kv_connector": "UCMConnector",
    "kv_connector_module_path": "ucm.integration.vllm.ucm_connector",
    "kv_role": "kv_both",
    "kv_connector_extra_config": {"UCM_CONFIG_FILE": sys.argv[1]}
}))
PY
)
  printf '%s\n' "$SERVED_MODEL" > "$RUN/model-name"
  exec vllm serve "$MODEL" --host 127.0.0.1 --port 8090 \
    --served-model-name "$SERVED_MODEL" --tensor-parallel-size 8 \
    --data-parallel-size 1 --enable-expert-parallel --quantization ascend \
    --no-enable-prefix-caching --kv-transfer-config "$transfer"
)
```

先检查 [UCM 配置入口][ucmconfig]、`ASU backend=nids`、`KVClient[NIDS] initialized`、各 worker 的设备与实际建链信息。首次服务就绪后，在同一容器的另一终端生成**一次**请求。首段放本轮唯一标识，提示词要覆盖完整缓存块且不超过模型上下文。

```bash
python3 - "$RUN" <<'PY'
import json, pathlib, sys, uuid
root = pathlib.Path(sys.argv[1])
prompt = f"Session {uuid.uuid4().hex}\n" + "Review the workshop agenda. " * 128
prompt += "\nThe workshop is in Shanghai. Which city hosts it? Answer with the city only."
with (root / "request.json").open("x", encoding="utf-8") as out:
    json.dump({"model": (root / "model-name").read_text().strip(),
               "prompt": prompt, "temperature": 0, "max_tokens": 128}, out)
PY
```

发送请求。第一次设置 `PHASE=write`。确认持久化完成后正常退出本次推理进程，保留盘框数据及请求文件，在相同设备、模型和命名空间上重启引擎。服务再次就绪后设 `PHASE=readback`，只重复下面的请求，**不要重新生成请求文件**。

```bash
curl --noproxy '*' -fsS -H 'Content-Type: application/json' \
  --data-binary "@${RUN:?}/request.json" \
  -o "$RUN/${PHASE:?}.json" http://127.0.0.1:8090/v1/completions
```

原记录的连续两次请求适合快速检查命中。上面的探针增加了重启边界，但仍需核查数据来源。正式 TC-02 还要用[原测试数据](../testcases/common/datasets/workshop.json)和[实际业务断言](../testcases/kvclient/TC-02/case.yaml)复验。

## 5. 怎样确认真实盘框通过

| 阶段 | 最少保留的证据 | 不能单独判定通过的现象 |
| --- | --- | --- |
| 加载和建链 | 镜像、源码、包与真实运行库摘要，实际后端、设备、对端和注册结果 | 能导入 UCM、库内有 NIDS 字样、Mock Server 连接成功 |
| 首次请求 | 回答正确，逐层保存、KV Client [提交写入][aio]及[完成状态][wait]与盘框记录可关联到本轮 | HTTP 200、异步提交成功、计数器有历史累计值 |
| 重启回读 | 引擎已更换进程。请求摘要一致，外部命中大于零，真实 GET 和逐层加载等待完成，回答正确 | 再次回答正确、耗时缩短、只看到命中日志 |
| 归档和清理 | 对照本轮写读键摘要或隔离空间里的对应记录，保存两阶段指标增量和退出状态。释放本轮进程、设备和测试数据 | FAKE 文件、其他批次的旧缓存、无法归属的全局流量 |

[客户端指标][nidsmetrics]中的 `kv_client_*` 可以复用，但同名指标不能区分 FAKE、测试替身和真实盘框。缺少必要的后端或读写证据时记为未完成。明确的业务断言失败记为失败。失败后不自动退回 FAKE，不清理其他批次。

### 故障定位

| 现象 | 优先检查 |
| --- | --- |
| 找不到库、符号或 ABI 版本不符 | [加载器][loader]实际选择的路径、C ABI、发送与等待算子、Agent 依赖。`g_current_log_level` 缺失时核对配套日志库 |
| 只建链成功，I/O 失败 | DEVICE 注册、对齐、名字与数值 ID 的对应关系、对端支持的对象大小和批量上限。同一进程的 NIDS 客户端应共享兼容的初始化配置 |
| 超时或外部命中始终为零 | 区分[提交和库内等待][timeout]。`asu_wait_timeout_ms`、`asu_query_timeout_ms` 不约束 NIDS 整次 I/O。检查写入是否完成、查询是否超时降级为未命中，以及重启前后的缓存键和分片 |
| 单卡通过，多卡失败 | 逐卡核对 ACL 编号、worker、设备地址和 DPU 映射，检查是否沿用了单卡固定设备号。用相同配置逐步增加卡数，保留首次失败的卡和阶段 |

原记录另列了 NIDS 的 `nids_product_pybind` 交互式测试。它可辅助隔离底层库问题，须使用相匹配的 Python ABI 和测试空间。该测试绕过 UCM 和 KV Client，不能代替以上验收。

## 6. 如果现场提供的是 ASU 服务

这条独立路径来自补充的 KV Client 配置和 A5 UBG 联调记录。以下以 [12 月 28 日 Wheel 使用的官方源码][real] 为准。可先评估该源码的 AICPU 能力，**当天发布的 FAKE Wheel 没有编入 AICPU**。

1. 在独立的 `develop` 固定提交源码副本中，用匹配的 CANN、HCOMM、HIXL 和 `ASU_HCOMM_ROOT` [构建工具][aibuild]。确认远端提供真实 KV 服务，协议和视图与客户端一致。
2. 按 [kv-test 示例][aiconf]准备独立的客户端文件和[视图文件][aiview]。替换两端地址、端口、设备和 ASU 列表，使用专用测试命名空间和本轮唯一 `kv.key_prefix`。配置中用绝对路径，同一轮保持 `kv.seed`、`kv.value_size` 一致。
3. 在隔离环境中逐条检查以下命令。`connect` 仅确认初始化。写入之前再次核对命名空间，读回要求 `--check` 一致性校验通过。

```bash
(
  set -eu
  cd "${UCM_DEVELOP_SRC:?}"
  test "$(git rev-parse HEAD)" = 918769fdac873e0a9e289afa08d510d44660b0e3
  export BUILD_DIR="${RUN:?}/build-kv-test"
  BUILD_KV_CLIENT_PROVIDER_AICPU=ON bash kv_semantics/kv_test/build.sh
  export KV_TEST_ASU_CLIENT_LIB="$BUILD_DIR/src/libkv_client.so"
  export KV_TEST_ASU_TRANSPORT_LIB="$BUILD_DIR/src/libkv_transport.so"
  export KV_TEST_CONFIG="${CONF:?}/kv_test_aicpu.conf"
  export PATH="$BUILD_DIR/kv_test:$PATH"
  kv-test config check
  kv-test connect
  # 仅在专用测试空间核对通过后，在本次交互终端输入 write 继续
  read -r -p "确认向本轮测试空间写入一个键？输入 write 继续 " answer
  [[ "$answer" == write ]] || exit 0
  kv-test store --count 1 --check
  kv-test exist --count 1
  kv-test retrieve --count 1 --check
)
```

**切换到推理时再核对三项。**

- [工具示例][aiconf]选用 `ubg`，[推理 YAML 示例][aiyaml]选用 `ubc_ctp`。部署 UBG 时两边都要明确选 `ubg`，核对本地每张逻辑卡的 EID、远端 EID 与监听端口。使用 UBC_CTP 时按服务端配套协议和地址配置，不能只换一个开关。
- UCM 推理包本身也要启用 ASUStore 和 AICPU。`kv-test` 读取的运行库与 Python 进程实际加载的库需分别核实。推理改用 `asu_trans_provider_backend: aicpu`，不带入 NIDS 配置。按场景确认 `use_layerwise`，示例默认关闭。
- 按 [develop 的配置语义][aiyaml]核对名称与物理 ID 的对应关系。将旧配置 `[1]` 换成 `"1"` 会按名字计算 ID，不能假设仍然访问编号 1。先验证单端点、小数据读写，再扩大到多卡、多个 ASU 及重启回读。

现场多卡排障可按逻辑卡、端点、链路、单条 I/O、模型推理的顺序逐层复现。材料中个别设备或版本的故障记录仅作排查线索。盘框升级、网络变更、复位和清空共享资源均不属于本验证流程。

## 7. 接入每日看护前还缺什么

当前路径为北京时间调度服务 → `kvclient-daily.timer` → [正式服务](../deploy/daily/kvclient-daily.service) → [批次入口](../scripts/daily/nightly.py) → [逐组执行](../scripts/daily/matrix.py) → [Docker 入口](../scripts/run-a2-docker-daily.sh) → [容器内编排](../scripts/run-daily.sh)。A5 使用 Script，按[任务顺序](../workflows/daily-wheel.json)下载、安装、启动、写入、重启、回读。现有四组[正式批次](daily-harness-design.md#四用例正式定时结果)证明了 FAKE 路径，未覆盖 NIDS、真实 ASU 或 DSH。

| 现有约束 | 后续改造时的核对点 |
| --- | --- |
| [用例计划](../tasks/daily/plans.py)和 [Nightly 包校验](../tasks/daily/nightly_contract.py)限定 FAKE | 分开核对包内能力、站点所选后端和实际运行证据。不得把试验包重命名为正式包 |
| [UCM 配置生成](../tasks/daily/fake_store.py)和 [Mooncake 配置](../tasks/daily/connector_adapters.py)分别设置 FAKE | 在站点选择相匹配的连接配置和只读依赖，独立预检容器设备、网络、命名空间和动态库 |
| [证据采集](../tasks/daily/cache_evidence.py)依赖本地对象和 FAKE 日志 | 保留回答、写入、命中、等待及本轮对象关联要求。真实后端改采集盘框证据，不能仅删掉文件断言 |

正式验证前需要现场提供接口类型及版本、已分配的测试资源和一次独立联调报告。记录运行 ID、模型和并行参数、构建来源、实际加载的运行库、两阶段请求与证据摘要、资源释放及结果。配置密钥留在站点。

[nids]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/docs/zh/guide/nids.md#L1-L31
[pipeline]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/ucm/store/pipeline/connector.py#L296-L300
[client]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/ucm/store/asu/cc/asu_store.cc#L287-L310
[init]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/src/client/kv_client_nids_impl.cc#L113-L241
[build]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/CMakeLists.txt#L35-L48
[buildsrc]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/src/CMakeLists.txt#L120-L146
[devcm]: https://github.com/ModelEngine-Group/unified-cache-management/blob/918769fdac873e0a9e289afa08d510d44660b0e3/kv_semantics/CMakeLists.txt#L44-L49
[devstore]: https://github.com/ModelEngine-Group/unified-cache-management/blob/918769fdac873e0a9e289afa08d510d44660b0e3/ucm/store/asu/cc/asu_store.cc#L603-L642
[mcsdk]: https://github.com/ModelEngine-Group/unified-cache-management/blob/9ab97778d52d349bc8d257a4ab346fe7ebd91959/kv_semantics/CMakeLists.txt#L42-L49
[abi]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/third_party/nids_abi/nids_kv_abi.h#L30-L64
[tool]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/kvc_test_tool/README.md#L11-L49
[toolbuild]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/kvc_test_tool/scripts/build-kv-link.sh#L196-L226
[testconf]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/kvc_test_tool/conf/demo_npuio_test_config.conf
[clientconf]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/kvc_test_tool/conf/demo_npuio_kv_client.conf
[mr]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/src/client/kv_client_nids_impl.cc#L1249-L1288
[demo]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/kvc_test_tool/input/input.txt#L37-L48
[toolexit]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/kvc_test_tool/src/main.cc#L160-L172
[input]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/kvc_test_tool/input/README.md#L29-L43
[resolve]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/src/client/kv_client_nids_impl.cc#L342-L346
[setup]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/setup.py#L201-L237
[runtime]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/src/common/runtime/CMakeLists.txt#L1-L10
[yamlex]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/examples/ucm_config_asu_nids.yaml#L10-L52
[check]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/ucm/store/asu/cc/asu_store.cc#L786-L798
[loader]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/src/client/nids/nids_library.cc#L168-L237
[cfg]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/src/client/utils/config_utils.cc#L170-L223
[merge]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/ucm/store/asu/cc/asu_store.cc#L347-L367
[ns]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/ucm/store/asu/cc/asu_store.cc#L646-L666
[fawa]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/ucm/store/asu/cc/asu_store.cc#L258-L271
[devns]: https://github.com/ModelEngine-Group/unified-cache-management/blob/918769fdac873e0a9e289afa08d510d44660b0e3/ucm/store/asu/cc/asu_store.cc#L184-L213
[ucmconfig]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/ucm/utils.py#L78-L97
[submit]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/ucm/store/asu/cc/asu_store.cc#L619-L635
[timeout]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/docs/zh/guide/nids.md#L65-L80
[nidsmetrics]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/docs/zh/guide/nids.md#L124-L141
[provider]: https://github.com/ModelEngine-Group/unified-cache-management/blob/918769fdac873e0a9e289afa08d510d44660b0e3/kv_semantics/docs/zh/guide/kv-client-user-guide.md#L41-L49
[aiv]: https://github.com/ModelEngine-Group/unified-cache-management/blob/918769fdac873e0a9e289afa08d510d44660b0e3/examples/ucm_config_asu.yaml#L14-L34
[real]: https://github.com/ModelEngine-Group/unified-cache-management/blob/918769fdac873e0a9e289afa08d510d44660b0e3/kv_semantics/docs/zh/guide/kv-client-user-guide.md#L99-L136
[aibuild]: https://github.com/ModelEngine-Group/unified-cache-management/blob/918769fdac873e0a9e289afa08d510d44660b0e3/kv_semantics/kv_test/build.sh#L8-L23
[aiconf]: https://github.com/ModelEngine-Group/unified-cache-management/blob/918769fdac873e0a9e289afa08d510d44660b0e3/kv_semantics/kv_test/kv_test_aicpu.conf#L25-L62
[aiview]: https://github.com/ModelEngine-Group/unified-cache-management/blob/918769fdac873e0a9e289afa08d510d44660b0e3/kv_semantics/kv_test/kv_view_aicpu.conf
[aiyaml]: https://github.com/ModelEngine-Group/unified-cache-management/blob/918769fdac873e0a9e289afa08d510d44660b0e3/examples/ucm_config_asu_aicpu.yaml#L14-L42
[testentry]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/kv_test/src/kv_runtime_proxy.cc#L108-L117
[aio]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/src/client/kv_client_nids_impl.cc#L834-L851
[wait]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/src/client/kv_client_nids_impl.cc#L1061-L1074
[ninput]: https://github.com/ModelEngine-Group/unified-cache-management/blob/bbe649de485b6bda240d3a250b845eb902c78692/kv_semantics/kvc_test_tool/conf/CONFIG_README.md#L121-L135
[wheel]: https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/52175962396/job/161342036361
[mc]: https://github.com/xiaotangyuan528/Mooncake/blob/137619f02753ebe9b55d6304746ac73fb791b887/.github/kvclient/Dockerfile#L7-L13
