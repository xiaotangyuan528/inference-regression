# A5 单机联调方案 · MiniMax-M2.7、UCM 与 KV Client

A5 正式四组的顺序、制品和部署步骤见[正式四用例站点](a5-ucm-daily.md#正式四用例站点)。本文保留 MiniMax 单组的配置和验证过程。

已有 MiniMax 站点可[追加 DeepSeek，按两组串行执行](a5-ucm-daily.md)。下文记录 TC-02 单组部署和实测结果。

**目标**　在一台 8 卡 Ascend 950PR 上，用当天的 A5 Nightly Wheel 运行 TC-02。第一次推理把缓存逐层写入 FAKE，重启推理引擎后再次提问，验证回答、外部命中、逐层加载和实际文件读取。一次成功的功能联调应能从批次报告追溯到发布包和源码。

本文替换旧材料中的「公共前置步骤」和「MiniMax 源码部署」。保留单机八卡、固定推理镜像、FAKE 目录跨重启保留的做法。只验证 MiniMax-M2.7 W8A8-QuaRot。原报告是 M2.5，同事的机器、代理、路径、已运行容器和进程均不用复用。

- 现场操作直接看[在 A5 上执行](#在-a5-上执行)与[如何判定通过](#如何判定通过)。
- 出包同事看[公共前置步骤的修改](#公共前置步骤的修改)。框架维护者看[安装与执行](#安装与执行)和[异常定位](#异常定位)。
- 首次目标是脚本模式手动触发正常服务。关闭通知、自动补构建和 RC 发布。单次功能通过后，再单独验证定时触发。

## 方案总览

```text
官方 develop 的一个提交
    ↓
个人 Fork 的独立 Workflow，目标 A5
    ↓  联合编译一次、干净容器安装、加载五个库
GitHub 预发布，交付一个 Wheel、包信息和校验值
    ↓
A5 宿主机查找当天最新 A5 包，选定后锁定版本及摘要
    ↓
固定 Docker 镜像，安装本批 Wheel，挂载 MiniMax-M2.7 主权重
    ↓
首次回答与逐层写入 → 重启引擎，保留 FAKE → 重放请求与逐层回读
    ↓
复核安装文件、写入 4 项、回读 6 项和资源清理，归档报告
```

| 前期证据 | 可以确认 | 当时待验证的内容 |
|---|---|---|
| 同事 M2.5 报告 | 同进程重复请求命中 HBM 4 个块，外部 0 个。重启后 HBM 0 个，外部 4 个 | 新模型、新 Wheel 和逐层读写需另取证 |
| [M2.7 历史现场记录](tc02-a5-trial.md)，运行 `c1bcca7f-82b0-4987-97f8-5b4ec9a0f878` | A5 上 rc13 写入 4/4、回读 6/6，约 438 秒。该版曾单独编译 KV Client | 当天 Nightly 使用一次联合编译，需在同环境复验 |
| [第一次试包](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51236469363)及[第二次试包](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51240398462) | ARM64 编译、安装、五库加载和最终库的注册接口已核对，`kv-test` 不在包内 | 构建器基于 CANN 9.1.0。950PR、CANN 9.2.1 上的推理和读写由现场验收 |

## 现场验证记录

2026 年 12 月 24 日，A5 950PR 共享八卡通过 TC-02。主机与 GitHub 相差约 8 小时，站点保留原服务，仅用一次性 120 秒倒计时触发。此前凌晨因显存不足中止的批次单独保留。

| 核对项 | 现场证据 |
|---|---|
| 看护入口 | [框架 1732041](https://github.com/xiaotangyuan528/inference-regression/commit/1732041ac820d60cb1a6fe251f19c22c5025b6ef) · `kvclient-daily.timer` → `kvclient-daily.service` → Script → Docker |
| 运行与结果 | `490384c4-6889-4865-876b-67b987ba8264` · `DAILY_STATUS=passed NOTIFICATION=disabled SERVICE_EXIT=0` |
| 制品 | [构建 51493390931](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51493390931) · [A5 Nightly 第 2 版](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-nightly%2Fa5-develop-20261224-2) · `0.1.0.dev20261224002+develop.a5` |
| 源码与 Wheel | 源码 `ca0eb894b6d6f44443b7661b1f44bb6b3901465a`，Wheel SHA-256 `5296e44e748ec782b1bbdfb19959bbaa9d2d5e08760bed69c7235c4d95923c66` |
| 用例内各步骤耗时 | 取包交接 0.308 秒，安装 8.528 秒，首次启动 202.531 秒，写入 21.357 秒，重启 193.553 秒，回读 18.350 秒 |

六步合计 444.627 秒，其中两次引擎启动合计 396.084 秒。批次选包和外部下载在用例开始前执行。可在本次运行的 `output/write/test-report.json` 和 `output/readback/test-report.json` 复核业务断言。上述结果来自服务日志，历史 rc13 的逐项统计仅对应原运行。

本次验证覆盖一次性触发和当日 Wheel 的实际运行。长期凌晨出包与看护衔接、DSH、通知和 RC 放行需单独验收。

## 公共前置步骤的修改

### 1. 用出包任务代替每台机器克隆和编译

出包仓是 `xiaotangyuan528/unified-cache-management`。工作流从官方 `ModelEngine-Group/unified-cache-management` 的 `develop` 解析本轮源码提交。分别记录 `source_sha` 和 `workflow_sha`，避免把 Fork 里的旧业务代码当作本轮源码。现场无需克隆、编辑 `setup.py`、执行 `pip install -e .` 或手工补编译依赖。

| 原材料 | 本次做法 | 依据 |
|---|---|---|
| 手改 `kv_types.h` 到 256 槽 | 保持[官方默认 128 槽](https://github.com/ModelEngine-Group/unified-cache-management/blob/eb325cc539097468a2382c3ffca08f1f578a740c/kv_semantics/include/kv_types.h#L226-L227)，每槽 4160 字节 | 现场探针的 532480 字节与默认值一致。rc13 已通过本用例，暂无证据要求扩容。高并发压测另做对照 |
| 在根 `setup.py` 增加全局 PIN 关闭参数 | UCM 保留 PIN，仅对 A5 的 KV Client 运行库关闭 | 全局参数会影响两个模块。独立设置可复用已通过的注册接口组合 |
| 手动下载 fmt、spdlog、pybind11、zlib，关闭依赖下载 | 构建机处理源码依赖，推理机只安装已核对的 Wheel | 这些依赖用于构建。看护部署包另带运行工具及 `wrapt 1.17.2` |
| 复用同事容器，现场改引擎源码 | 使用固定基础镜像生成看护镜像并记录 ID | 兼容修复可重复，宿主机其他容器与主权重不变 |
| `kv_ns_ids: [100]` | 单命名空间使用 `kv_ns_ids: "100"` | [本轮源码](https://github.com/ModelEngine-Group/unified-cache-management/blob/eb325cc539097468a2382c3ffca08f1f578a740c/ucm/store/asu/cc/asu_store.cc#L184-L211)接受字符串或字符串映射。[官方示例](https://github.com/ModelEngine-Group/unified-cache-management/blob/eb325cc539097468a2382c3ffca08f1f578a740c/examples/ucm_config_asu.yaml#L24-L26)说明迁移后物理 ID 改变，需从新缓存开始 |

### 2. 解决 950PR 上的内存注册问题

此前在 950PR、vLLM-Ascend 0.30.0、CANN 9.2.1 上对同一类缓冲区做过对照。V2 传入 `MAPPED | PINNED` 返回 `107000`，改用 V2 的 `MAPPED` 完成注册、取指针和释放。rc13 走的是另一条已跑通路径，KV Client 使用 `aclrtHostRegister`。该证据只覆盖这一组运行栈和调用路径，不能据此断定所有 A5 或所有模型都会失败。

[出包 Workflow](https://github.com/xiaotangyuan528/unified-cache-management/blob/d9e83e0c258c59bc5c288a15ba2dfab2577dc70c/.github/workflows/kvclient-wheel.yml#L426-L446)设置 `PLATFORM=ascend`、`UCM_BUILD_CPU_ARCH=arm64`、`UCM_MAJOR_VERSION=1` 和 `BUILD_UCM_ASU=1`。FAKE 是本轮唯一编译的传输后端。开启 ASU Store 适配不会连接真实盘框。

- A5 构建时由 Workflow 临时生成 CMake 配置。等子目录创建好目标，`kvclient_configure_pin` 只从 `kv_buffer_runtime` 的编译定义移除 `ASCEND_SUPPORTS_REGISTER_PIN=1`。`KV_CLIENT_SUPPORTS_REGISTER_PIN` 是该 Workflow 定义的选项，直接向官方项目传同名变量无法替代这段逻辑。
- 复核[实际编译命令](https://github.com/xiaotangyuan528/unified-cache-management/blob/d9e83e0c258c59bc5c288a15ba2dfab2577dc70c/.github/workflows/kvclient-wheel.yml#L530-L546)，确认两个 `ascend_buffer.cc` 各编译一次。UCM 侧保留宏，KV Client 侧不含宏。最终再核对 `libkv_transport.so` 引用 `aclrtHostRegister`，`ucmtrans` 继续引用 `aclrtHostRegisterV2`。只查看全局 CMake 缓存不足以确认两边的行为。
- [在干净容器验包](https://github.com/xiaotangyuan528/unified-cache-management/blob/d9e83e0c258c59bc5c288a15ba2dfab2577dc70c/.github/workflows/kvclient-wheel.yml#L639-L654)。五个交付库为 `libkv_client.so`、`libkv_transport.so`、`libkv_metrics.so`、`libasustore.so` 和 `libkv_metrics_ucm_adapter.so`。逐一核对链接、安装与加载。`kv-test` 可随默认目标编译，交付包排除它和驱动 HAL。
- 发布清单要求 `chip=A5`、`runtime=ascend`、`ucm_register_pin=true`、`kv_client_register_pin=false`。这里的 A5 是运行目标。是否兼容目标驱动和 9.2.1 运行栈，仍要看真机。

## 2026 年 12 月 23 日的联调基线

[12 月 23 日的 Nightly](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-nightly/a5-develop-20261223) 由[任务 51242292545](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51242292545)手动触发发布。已从公开下载地址取回三份附件，与构建原件逐字节一致。独立临时目录按 CPython 3.12、Linux ARM64 安装，核对 17 个原生库和 `ucm/__init__.py`。安装文件比对未执行本地 NPU 推理。

| 记录 | 本次值 |
|---|---|
| 版本 | `0.1.0.dev20261223001+develop.a5` |
| 官方源码 | [`eb325cc539097468a2382c3ffca08f1f578a740c`](https://github.com/ModelEngine-Group/unified-cache-management/tree/eb325cc539097468a2382c3ffca08f1f578a740c) |
| 出包脚本 | [`d9e83e0c258c59bc5c288a15ba2dfab2577dc70c`](https://github.com/xiaotangyuan528/unified-cache-management/blob/d9e83e0c258c59bc5c288a15ba2dfab2577dc70c/.github/workflows/kvclient-wheel.yml) |
| Wheel SHA-256 | `6beedf3335d9a395f53927978af194cffd730363ff2557b558f4057cbbd1dbdc` |
| wheel-result.json SHA-256 | `d8ece2560cc9e83efee2124939580e4bdea6f4587da95f32550459ab61bcb759` |
| 现场进度 | 当日 A5 Nightly 仍须在 950PR 上运行 TC-02。历史 rc13 报告不可替代本轮结果 |
| 看护部署包 | [12 月 23 日联调版](daily-harness-design.md#2026-12-23按发布记录读取当日-nightly)，框架提交 [`0ef6d52`](https://github.com/xiaotangyuan528/inference-regression/tree/0ef6d52e8862cd89c53ec31eac5b2a77f3469a70)。八份附件已匿名下载并校验。公开版 `install.py` 选中上表 A5 包，返回 `NIGHTLY_DOWNLOAD=verified` |

本轮有两项额外记录。看护端的 Linux 离线测试通过 450 项 Python、17 项 Node 及本地编排回环。出包仓的另一条 [Push Commit Checks](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51242192125) 有两项失败，[Black](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51242192125/job/158281080624) 要求调整原有 `.github/release/kvclient_wheel_plan.py` 的排版，[日志性能测试](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51242192125/job/158281080932) 的比值 1.13615 超出阈值 1.1。两项未通过的检查需另行跟踪。本轮使用预发布包做功能联调，不作为正式发布依据。

## 在 A5 上执行

在 **Linux ARM64 宿主机** 操作。预备 Python 3.9 及以上、Git、Docker、systemd、npu-smi 和已分配的 0 至 7 号卡。部署及启动使用 root。确认本机具备以下输入。

| 输入 | 本次值 |
|---|---|
| 完整主权重 | `/home/models/MiniMax-M2.7-w8a8-QuaRot`，需有配置、量化描述、权重索引和全部分片 |
| 本地基础镜像 | `quay.io/ascend/vllm-ascend:v0.30.0-a5`，容器使用 CPython 3.12、Linux ARM64 |
| 运行环境 | Ascend 950PR，驱动可用，CANN 9.2.1。新装通过站点模板默认共享八卡，保留原有进程 |
| 工作盘 | 新装默认 `/home/kvclient-daily`。按实际站点配置检查空间，环境最低要求 30 GiB |
| 下载 | 宿主机能访问看护仓与出包仓的 GitHub API、Releases 和附件下载地址。服务器无需仓库写权限 |

### 下载统一安装器

新装和升级都从[看护部署包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261226.3)取得 `install.py`。包名中的 `a2` 是历史名称。A5 的业务 Wheel 按站点 `environment` 选择，每个批次单独解析。建议在空目录执行。企业网络应先用 `export UCM_CA_BUNDLE=/实际路径/公司证书.pem` 指定可信 CA。已有站点可沿用 `daily.env` 中的证书路径，不要把含凭据的文件作为 Shell 脚本加载。

```bash
set -e
base=https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.3
tls=()
if [[ -n ${UCM_CA_BUNDLE:-} ]]; then tls=(--cacert "$UCM_CA_BUNDLE"); fi
for f in install.py SHA256SUMS; do
  curl -q -fLsS "${tls[@]}" --proto '=https' --proto-redir '=https' --retry 3 -o "$f" "$base/$f"
done
grep -E '^[0-9a-f]{64}  install\.py$' SHA256SUMS | sha256sum -c -
```

### 已安装过每日服务

确认当前无运行中的批次或在等待的定时器。上版 `0ef6d52e` 与其他受支持提交见[升级基线](../config/upgrade-bases.json)。原站点的镜像、模型、模式、代理、证书和通知保持不变。升级器先在配置目录内备份站点文件和提交号，再用同一个 Git bundle 快进。只在显式指定 `--nightly` 时切换取包渠道，移除旧的候选版本和清单摘要，关闭自动补构建和 RC 发布。保留现有服务单元。

```bash
/usr/bin/python3 install.py --upgrade --nightly
```

`UPGRADE_OK` 表示升级已核对提交。单独升级不占用推理卡，不启用定时器。可在升级时加 `--run` 手动执行一次，或加 `--enable-timer` 检查并切换到每日定时，两者互斥。已有站点不需要再传一次模型或镜像参数。独立的 `manual-tc02.sh` 用于指定 RC 复验。手动验证每日 Nightly 使用已安装站点的 `tc02.sh manual`。

### 首次安装

在新机器上使用同一份 `install.py`。首次安装检查模型和八卡条件，准备固定镜像，写入站点配置，默认保留定时器未启用状态。在有代理的环境中，从能访问 GitHub 的终端执行。

```bash
/usr/bin/python3 install.py --nightly --environment a5 --mode script --notify off --import-https-proxy-if-set
```

首次安装、升级完成后都可用 `bash /opt/inference-regression/deploy/daily/tc02.sh manual` 运行一次服务。单独核对今天的取包可用 `python3 install.py --verify-nightly --environment a5`，在手动命令的终端配置好证书与代理。定时与手工运行使用相同的 `kvclient-daily.service`，只在定时触发时等包。

### 证书和制品校验

优先使用可信 HTTPS。新站点可用 `--ca-bundle /path/to/company-ca.pem` 指定证书。旧站点可执行 `bash /opt/inference-regression/deploy/daily/tc02.sh settings --ca-bundle /path/to/company-ca.pem`。不在全局设置跳过证书检查。

若公开下载遇到自签名或缺少颁发者证书，又没有显式 CA，安装器只对已绑定大小与摘要的归档重试。匿名取包只接受和[独立摘要](../config/nightly-pins.json)一致的当前 A5 包。新版本摘要未知时停止，不能一直沿用今天的校验值。长期每日运行应配置可信 CA。此例外不适用于带凭据的请求。

## 安装与执行

### 站点如何组装 TC-02

1. 站点配置 `/etc/ucm-daily/nightly.json` 指定 `environment=a5`、`mode=script` 和固定镜像 ID。[每日套件](../testcases/kvclient/suite.yaml)只启用 [TC-02](../testcases/kvclient/TC-02/case.yaml)。脚本模式按顺序执行，无需 DSH 密钥。
2. `/etc/ucm-daily/daily.env` 记录 `UCM_DAILY_WHEEL_CHANNEL=nightly`、`UCM_NOTIFY_WHEN=off`、`UCM_AUTO_BUILD=0`、`UCM_RC_PUBLISH=0`。只核对这些键，不要把整个环境文件贴入日志。批次预检检查模型、镜像、设备和工作盘。
3. 根据北京时间日期和 A5 前缀 `kvclient-nightly/a5-develop-YYYYMMDD` 选择当日已公开的最高序号。核对 Release、tag 指向的提交、Actions 成功记录、版本与三个附件。版本示例为 `0.1.0.dev20261223001+develop.a5`。最新包不合格就停止，不改用前一包。
4. 宿主机只为本批暂存这份包。Docker 的下载步骤核对挂载的暂存文件。安装后比对实际导入路径与原生库内容。核对证据位于 `output/runtime/nightly-install.json`。同一批的两次引擎启动使用同一份 Wheel、权重和镜像。
5. [A5 配置](../environments/profiles/a5/profile.minimax-w8a8-tp8.yaml)指定 TP8 场景的引擎选项。新装共享模式按八张卡中空闲显存最少的卡计算可用预算，默认预留 8 GiB，显存比例上限 0.85。以本轮报告 `sharedHbm.TC-02` 为准。余量不足停止，不清理其他人的任务。

### 关键参数

| 参数 | A5 生效值 | 原因 |
|---|---|---|
| 权重与并行 | W8A8-QuaRot，`--quantization ascend`，TP8，`expert_parallel: false` | 沿用已通过的 M2.7 路径，避免进入该版本的 MC2 分支 |
| 运行方式 | `--enforce-eager`，开启前缀缓存，最大上下文 4096，单并发，最大回答 768 tokens | 固定短问答验证，保留足够前缀供外部缓存读写 |
| 融合路径 | `ascend_fusion_config.fusion_ops_gmmswigluquant=false` | 避开现场 0.30.0 镜像的 WeightNZ 算子问题 |
| BF16 兼容 | [镜像构建脚本](../docker/daily/ascend_swiglu.py)核对版本、文件摘要，对已知源码把 sigmoid 输入转换成 FP32 | 在新镜像层处理，不修改模型权重或正在运行的容器 |
| Connector | `UCMConnector`，`kv_role=kv_both`，`UCM_CONFIG_FILE` 指向当轮生成的配置 | 同一轮既保存又加载 |
| 后端 | `store_pipeline: ASU`，`asu_mode: client`，`asu_trans_provider_backend: fake` | 经过 KV Client，数据写到本轮文件目录 |
| 缓存 | `kv_ns_ids: "100"`、`use_layerwise: true`、`asu_fake_backend_complete_immediately: false` | [配置生成器](../tasks/daily/fake_store.py#L25-L40)按用例覆盖模板，检查运行目录生成的 `ucm.yaml` |

`107000`、融合算子异常、BF16 编译错误和命名空间类型错误发生在不同位置。改变显存比例不能修复注册接口或 YAML 类型问题。把旧报告的 196608 上下文、固定 85% 显存、示例端口或私有 IP 全部复制到新站点会引入额外变量。

### 一次请求怎么验证

- 写入阶段使用[固定材料](../testcases/common/datasets/workshop.json)，其中研讨会地点是上海，深圳团队仅负责运输。模型回答经[归一化](../tasks/daily/reference_data.py#L9-L28)后与候选答案逐一比较。允许 `Shanghai`、`上海` 等已列入的表述。仅包含“上海”或前后两次都答错，不能通过。
- 写入完成后，保留本批 FAKE 文件、路径、命名空间和原始请求。只重启本轮引擎，等待服务重新就绪再重放请求。不依赖同事环境返回 404 的 `/reset_prefix_cache`，也不按进程名批量停止服务。
- 回读阶段对比本请求前后的指标增量，对本轮新增文件监听首次读取。新文件数与历史报告的 32 或 144 不必一致，命中率 97.7% 也不作为硬阈值。若监控队列溢出，文件读取证据不完整，本轮不得通过。

## 如何判定通过

先看批次输出的 `DAILY_MODE=script`、`NIGHTLY=kvclient-nightly/a5-develop-…`、`RUN_ID`。六个动作 `download → install → start → write → restart → readback` 都要成功。再核对[指标映射](../tasks/daily/connector_adapters.py#L22-L50)和[证据判定](../tasks/daily/cache_evidence.py#L98-L132)。

| 阶段 | 检查项 | 通过条件 |
|---|---|---|
| 写入 1 | `answer_correct` | 首次最终答案符合题库 |
| 写入 2 | `no_cache_errors` | 写入期未发现相关错误 |
| 写入 3 | `kvclient_write_observed` | `ucm:save_bytes_total` 增长，且本轮新增 FAKE 对象 |
| 写入 4 | `layerwise_write_observed` | `ucm:connector_save_kv_layer_duration_ms_count` 增长 |
| 回读 1 | `answer_correct` | 重启后最终答案独立通过同一规则 |
| 回读 2 | `no_cache_errors` | 回读期未发现相关错误 |
| 回读 3 | `external_hit` | `ucm:ucm_hit_tokens_total` 增长 |
| 回读 4 | `kvclient_load_observed` | `ucm:load_bytes_total` 增长 |
| 回读 5 | `layerwise_wait_completed` | `ucm:connector_wait_for_layer_load_duration_ms_count` 增长 |
| 回读 6 | `written_objects_read` | 实际观察到读取本轮新增的 FAKE 对象 |

两个阶段还要有逐层 Connector、FAKE 后端和正确缓存路径的日志。指标缺失或请求无法执行记为 `incomplete`。证据齐全而业务断言不满足记为 `failed`。功能通过要求写入 4/4、回读 6/6，且批次显示 `DAILY_STATUS=passed NOTIFICATION=disabled SERVICE_EXIT=0`。复核资源释放和报告归档，避免服务退出后仍有本轮残留进程。共享卡仅做功能联调。

### 查看进度和结果

在另一个终端跟踪日志。按 Ctrl+C 只停止查看。完成后再独立执行报告核对。

```bash
python3 /opt/inference-regression/daily.py logs --case TC-02 -f
```

```bash
python3 /opt/inference-regression/daily.py report --verify
```

使用终端打印的 `BATCH_REPORT` 查批次 `summary.json`。从同批次的 `DAILY_RUN` 和 `RUN_ID` 定位用例目录。检查 `output/wheel-result.json`、`output/runtime/nightly-install.json`、`output/write/test-report.json`、`output/readback/test-report.json`。保留两阶段的 `observations.json`、`io.json` 及引擎日志。审核时记录下面这一行。

| 日期 | A5 Wheel 版本和 SHA-256 | 源码及出包运行号 | 镜像 ID | 批次和用例运行号 | 写入 | 回读 | 清理与归档 |
|---|---|---|---|---|---|---|---|
| 现场填写 | 以本轮实际包为准 | 取自同轮清单 | 取自站点 | 同批次 | 待测 | 待测 | 待核对 |

## 异常定位

| 现象 | 优先检查 | 后续处理 |
|---|---|---|
| 找不到 A5 包、限流或证书失败 | 北京日期、发布状态、站点代理和 CA、清单摘要 | 等待本轮成功或修复连通性。保持当日 A5 选包规则 |
| 升级器拒绝执行 | 已安装提交、工作区、配置、镜像及服务是否空闲 | 按提示核对受支持基线，保留旧环境和日志，不强制覆盖 |
| `start` 报 `107000` | `output/write-engine.log` 第一处注册错误、Wheel SHA、实际加载的库及宿主驱动 | 先确认该错误来自内存注册。对比本轮注册接口与 rc13，不能仅看模型名 |
| `EZ1013` 或 `tl.sigmoid` 编译异常 | 镜像 ID、版本、融合开关、镜像补丁摘要 | 用验证过的镜像配方重新构建，避免修改运行中的容器 |
| `kv_ns_ids` 类型错误 | 生成的 `output/ucm.yaml` | 单命名空间必须是字符串，重启前后沿用同一目录 |
| 外部未命中或回读证据缺失 | `readback.log`、`output/readback-engine.log`、原请求、路径、文件读事件及指标增量 | 区分只命中 HBM、真实未命中和采集失败。不能用 HTTP 200 替代回读证据 |
| 服务清理时出现 `EngineDeadError` | 对照请求结束、SIGTERM、首次错误和资源释放的先后顺序 | 先查业务期错误，保留清理日志。若发生在请求完成前须查首个引擎错误 |

需做差异对照时可单次执行 `python3 /opt/inference-regression/daily.py replay 0.1.0rc13 --case TC-02`。独立保存对照报告，不以旧版通过覆盖当天结果。

## 从手动联调到每日运行

计划由出包侧在蓝区于北京时间 02:00 调用[出包入口](https://github.com/xiaotangyuan528/unified-cache-management/blob/1dc3d5763b3322e43687be36c51406c9931fba5a/.github/kvclient/dispatch_nightly.py)。12 月 24 日验证了单次外部触发。12 月 24 日复核出包仓时，Workflow 已启用，`KVCLIENT_NIGHTLY_CHIP=A5` 且 `KVCLIENT_NIGHTLY_PUBLISH=true`。长期外部调度由出包侧部署并留证。GitHub 自带的定时任务可能延迟，不能仅凭计划时间判定已出包。看护站点只读下载。

以下命令用于时钟正常且未启用时间补偿的站点。先执行只读检查，通过后再按需启用北京时间每天 03:00 的定时器。若已安装 `kvclient-beijing-clock.service`，请按[北京时间排期说明](beijing-schedule.md)检查或切换，避免重复启用。

```bash
bash /opt/inference-regression/deploy/daily/tc02.sh check-nightly
bash /opt/inference-regression/deploy/daily/tc02.sh enable-nightly
systemctl list-timers --all kvclient-daily.timer --no-pager
```

- 检查使用站点的可信 HTTPS 对比 GitHub 时间。时差超过 120 秒时停止。由管理员恢复时间同步后可重试。暂不方便校准整机时钟时，可用[北京时间补偿服务](beijing-schedule.md)先预览，再按检查结果操作。
- 启用前备份原定时器、站点路径记录及已失效的本项目单次倒计时。遇到其他覆盖配置、正在执行的服务或仍在等待的旧定时器时停止，保留现场。启用失败会尝试恢复原文件和启用状态。需要暂停后续定时执行时可用 `systemctl disable --now kvclient-daily.timer`，该命令不停止运行中的服务。
- `NIGHTLY_TIMER=waiting` 仅表明已排期。若当天 A5 包尚未公开或关联构建仍在运行，定时批次按站点 `build_wait_seconds` 等待，未配置时等待 3,000 秒，轮询间隔至少 300 秒。A5 双用例站点可[设置等待 5 小时、每 10 分钟查询一次](nightly-wheel.md#a5-缺包处理)。超时、摘要不符或可用显存不足均不能按成功计入，禁止回退到旧包。定时器不补跑关机期间的任务。
- 次日核对 `journalctl -u kvclient-daily.service -n 100 --no-pager -o cat` 和 `python3 /opt/inference-regression/daily.py report --verify --service`。同一批次需能关联定时器触发时间、服务调用、A5 版 Nightly、TC-02 写入 4 项和回读 6 项检查、资源清理和归档。共享卡及关闭通知的运行只适合功能联调，不能直接用于 RC 放行。

## 实现索引

| 入口 | 对应行为 |
|---|---|
| [出包配置](https://github.com/xiaotangyuan528/unified-cache-management/blob/1dc3d5763b3322e43687be36c51406c9931fba5a/.github/workflows/kvclient-wheel.yml) | 个人 Fork 的独立 Workflow 负责出包，不修改官方业务源码 |
| [install.py](../install.py#L355-L446) 与 [更新器](../deploy/daily/update_tc02.py#L166-L196) | 首装、校验归档、更新受支持站点、启动一次服务 |
| [站点设置](../scripts/daily/tc02_site.py#L398-L434) 与 [手动入口](../deploy/daily/tc02.sh#L53-L71) | 保存 Nightly 渠道，防止服务并行启动 |
| [批次执行](../scripts/daily/nightly.py#L333-L382) | 预检、选包、暂存、执行和归档 |
| [选包](../scripts/daily/nightly_wheel.py#L152-L211) 与 [制品校验](../tasks/daily/nightly_contract.py#L114-L134) | 校验 GitHub 运行和目标，拒绝错包 |
| [启动参数](../tasks/daily/engine_adapters.py#L63-L86) 与 [文件读取证据](../tasks/daily/cache_evidence.py#L29-L84) | 组装命令，用一次性监听采集回读证据 |
| [站点验收](../scripts/daily/tc02_acceptance.py#L210-L232) | 区分业务功能、资源释放、正式验收 |
