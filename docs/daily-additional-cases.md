# 每日核心看护自动化用例

[用例目录](../testcases/README.md)列出五组的可执行配置、启停方式和验收项。以下补充 A2 Docker 联调所需的证据。TC-01、TC-03、TC-04、TC-05 的步骤和判据已定义，当前每个组合都需要核对目标镜像、模型和设备拓扑。五组已接入同一 Docker 入口。新增四组完成离线模拟，尚无真机通过记录。

| 用例 | 引擎与 Connector | 模型 | 缓存模式 | 接入重点 |
| --- | --- | --- | --- | --- |
| TC-01 | vLLM-Ascend + UCM | DeepSeek-V4.1-Flash | 整 Block | 复用 UCM＋KV Client＋FAKE 的启动和读写流程，将逐层专用断言替换为整 Block 证据。 |
| TC-03 | vLLM-Ascend + Mooncake | GLM-5.3-Flash | 逐层 | 部署 Mooncake Store、Master 和兼容的 ExternalStore 插件，检查显存缓冲区注册与逐层读写。 |
| TC-04 | SGLang + Mooncake | DeepSeek-V4.1-Flash | 整 Block | 配置 SGLang HiCache 的 Mooncake 后端，确认实际缓存布局、外部加载和完成证据。 |
| TC-05 | SGLang + UCM | GLM-5.3 | 集中写入、逐层加载 | Direct Linker 通过 KV Client 写入 FAKE，重启后核对本轮文件访问及各逻辑层加载完成记录。 |

## 通用执行步骤

1. **准备。** 固定镜像摘要、引擎版本、模型权重版本及量化格式、分词器、运行拓扑、实际设备、候选 Wheel 的 SHA-256。Mooncake 组另记录 Mooncake 和插件的源码提交、插件及配套 SDK 库校验值。首次试跑先验证基础推理。每次运行预留独立的可写 FAKE 目录。
2. **启动。** 按用例加载 Connector、KV Client 和 FAKE，确认服务就绪。将初始化日志、实际启动参数、缓存布局、请求前的缓存目录清单和指标保存到本轮证据。若服务启动有预热写入，预热结束后再取基线。
3. **写入。** 使用同一份有足够可缓存前缀的长材料，问题只问研讨会所在城市。参考事实为“研讨会在上海举行，深圳团队仅负责寄送备件”。参考答案接受“上海”“在上海举行”及其明确等价表达。回复深圳、答非所问或存在矛盾判失败。保存请求、回答和请求前后指标，等待后端写入完成，并核对本轮请求产生的 FAKE 对象。
4. **重启。** 结束旧引擎及其 worker，保留同一 FAKE 目录，使用相同模型和缓存参数启动新引擎。Mooncake 组继续使用本轮配置并关闭可用于读回的原生内存池，按下节配置。
5. **回读。** 重放相同请求和可缓存 token 前缀，独立检查第二次回答，并采集本次请求的外部命中、KV Client 读取与加载完成证据。结合请求 ID、缓存 key 或独占环境下请求前后的计数关联证据。重复跑预热时出现的对象只能计入基线。
6. **归档。** 保留两次请求与回答、运行 ID、引擎及 Connector 日志、缓存模式证据、FAKE 文件差异、制品版本与校验值。所有断言满足才通过。已有证据证明结果错误或发生错误回退，判失败。缺可用环境、兼容制品或关键证据，判未完成。

## TC-01 独立判据

- 在 vLLM-Ascend 的 UCM 配置选择 ASU Store 和 FAKE，关闭逐层模式。实跑前按 DeepSeek-V4.1-Flash 的部署指南选定镜像、权重和拓扑。单台 A2 的 TC-02 配置无法代表该组合。 [vLLM-Ascend 模型部署](https://docs.vllm.ai/projects/ascend/en/v0.34.0rc/tutorials/models/DeepSeek-V4.1-Flash.html)
- 写入和回读均需要 UCM 日志或指标证明实际执行整 Block 路径，同时取得对应的 KV Client 读写完成证据。现有 TC-02 逐层计数和启动日志仅用于逐层用例。

## TC-03 与 TC-04 的 Mooncake 准备

1. 固定兼容引擎镜像。从部署指南指定的 Mooncake 开发仓取得带 ExternalStore 接口的源码，记录提交，构建并准备 Mooncake Store Python 扩展、库和 Master。使用同一 ABI 的 KV Client 源码，打开 `BUILD_MOONCAKE_PLUGIN`，将插件头文件目录指向同一 Mooncake 版本的 `external_store_plugin.h`，并启用 FAKE。发布镜像或制品时校验插件和 SDK 依赖库齐备。独立插件制品见 [双仓出包说明](daily-runtime.md#双仓候选包)。 [Mooncake＋KV Client 部署指南](https://github.com/ModelEngine-Group/unified-cache-management/blob/develop/kv_semantics/docs/zh/guide/mooncake-deployment.md)
2. 在独立运行目录生成 `kvclient.conf` 和视图配置。设置 `transport.provider_type=FAKE`、`transport.fake_backend.complete_immediately=false` 及独占的 FAKE 落盘目录。TC-03 使用 `inference.engine=vllm_ascend`。TC-04 使用 `inference.engine=sglang`，若镜像采用指南中的启动预热机制，在关闭内存池时按实际租户补预热对象大小。 [Mooncake＋KV Client 部署指南](https://github.com/ModelEngine-Group/unified-cache-management/blob/develop/kv_semantics/docs/zh/guide/mooncake-deployment.md#4-配置kvclient)
3. 按对应引擎的文档启动 Mooncake Master 和推理服务。将 `MC_EXTERNAL_STORE_PLUGIN` 指向插件绝对路径，并用 `MC_EXTERNAL_STORE_OPTIONS` 传入配置路径。校验实际 Python 环境加载的 Mooncake 包和库。以 worker 中插件初始化成功的记录作为接入证据。验证外部读回时设 `global_segment_size=0`，保留非零 `local_buffer_size`。 [Mooncake＋KV Client 部署指南](https://github.com/ModelEngine-Group/unified-cache-management/blob/develop/kv_semantics/docs/zh/guide/mooncake-deployment.md#5-启用-externalstore-并启动服务)

### TC-03 独立判据

> 2026-12-17 复核发现，当前 KV Client 的模型规格将 GLM-5.3-Flash 限定为 vLLM bulk 模式。下列逐层条件是原评审目标，尚无通过记录。[GLM-5.2 单机复现](a2-model-probe.md)仅用于验证逐层链路可行性，不能替代 TC-03。

- 使用目标 GLM-5.3-Flash 权重和镜像，按匹配版本部署 vLLM-Ascend 的 Mooncake Store。若基于指南的 v0.30.0 `AscendStoreConnector`，核对独立 Transfer Engine 分支已启用，记录缓冲区通过 Mooncake 注册的证据。检查 GLM-5.3-Flash 的镜像和 UCM 组合限制。 [缓冲区注册要求](https://github.com/ModelEngine-Group/unified-cache-management/blob/develop/kv_semantics/docs/zh/guide/mooncake-deployment.md#52-vllm-ascend-v0300-显存缓冲区注册要求) · [GLM-5.3-Flash 部署指南](https://docs.vllm.ai/projects/ascend/en/v0.32.0rc/tutorials/models/GLM5.3-Flash.html) · [UCM 发布说明](https://github.com/ModelEngine-Group/unified-cache-management/releases)
- 本轮请求须有逐层写入和重启后逐层读取完成的证据，且相应 FAKE 文件在写入阶段新增。仅有 Mooncake Put 成功或总命中数增加时，关键证据不足。

### TC-04 独立判据

- 固定支持 DeepSeek-V4.1-Flash 的 SGLang 镜像和拓扑，再接 HiCache 的 Mooncake 后端。从启动参数与运行证据确认实际使用整 Block 或对应的整页布局。
- 回读须同时取得 HiCache 外部预取完成、Mooncake ExternalStore 使用 KV Client 读取及 FAKE 来源的证据。HiCache 缓存 token 计数可作辅助。若目标镜像缺少整 Block 的证据，记录为未完成，并保留实际布局。

## TC-05 独立判据

- 目标镜像须支持动态 External Linker 及 GLM-5.3。启用 UCM 补丁，使用 DailyDirectLinker。独立配置 storage_backends 和 FAKE 缓存路径。rc5 提供 SGLang 0.5.20、0.5.21、0.5.22 的补丁映射，实际镜像兼容性须实测。
- 写入时，非空集中提交任务等待成功后记录 direct-save，同时要求本轮新增 FAKE 对象。重启后重放同一请求，检查这些文件的读取和 direct-load 事件。按配置的 TP 分片逐一核对从 0 到末层的完整记录，空任务、单纯预取计数或跨分片拼接均不算通过。
- 两阶段均检查 FAKE 路径、回答和错误日志。独占测试环境下按请求时间窗口取证，任何 TP 分片未上报或层数不一致均视为证据不完整。检查各阶段 io.json、observations.json 和引擎日志。

## 接入现有 Docker Workflow

五组使用同一 Docker 宿主入口 `scripts/run-a2-docker-daily.sh`。正式路径选择 `dsh`，在容器内加载候选包 Workflow，逐步调度 `download → install → start → write → restart → readback`。下载、校验、版本追溯、归档和清理可复用。每次启动分别保存启动参数。TC-01、TC-03 使用原 Connector 的观察子类记录整块或逐层回调。TC-04 检查 page_first 日志和外部预取计数。TC-05 记录 Direct Linker 的非空任务等待完成事件。五组回读均使用 Linux inotify 检查本轮新增 FAKE 文件的实际访问，独占运行目录，排除预热文件。文件读取不单独作为通过依据。

### 指定候选版本的单组或批量联调

每日自动选包、五组运行与汇总请使用[正式调度入口](nightly.md)。

1. 在宿主机复制 [批量配置示例](../examples/daily-matrix.json) 到 /etc/ucm-daily/cases.json，替换镜像 ID、权重路径和物理卡号。可只保留要运行的组。每组单机 TP 等于卡数，TC-02 固定八卡，FP8 权重需在该行增加 `"variant": "fp8"`。本入口不跨机器组网。按实际权重选择镜像，模型类型在挂载后校验。
2. 用 `source examples/kvclient-releases.env` 选择已核验的双仓候选包，按 [运行说明](daily-runtime.md) 设置 DSH 凭据、网关、CA、共享内存与超时。候选版本固定，建议同时固定清单 SHA-256。不要在配置中写入凭据。
3. Mooncake 使用已部署的 Master，镜像预装与接口提交一致的 Store 和推理引擎。宿主机 mooncake 字段指定不含凭据的 JSON，至少包括 master_server_address、正数 local_buffer_size（字节）及实际传输参数。TC-03、TC-04 只下载 Mooncake Release 的插件和 SDK，加载本次解压的 runtime/plugin/lib/libkvclient_mooncake_plugin.so。缺失时终止，禁止回退到镜像旧插件。框架将内存池设为零，生成独立配置，保留原配置。启动 Master 属于环境准备，编译插件由 Mooncake Fork 的 Actions 完成。
4. 运行 `python3 scripts/daily/matrix.py /etc/ucm-daily/cases.json`。各组串行调用 `bash scripts/run-a2-docker-daily.sh dsh`，每组独立运行 ID 和报告。末尾汇总所选组退出码，批次按优先级返回 3（编排违规）、2（未完成）、1（业务失败）、0（通过）。子集通过只代表所选组。
5. 仅调试某一组时也可沿用单组入口，设置 UCM_DAILY_CASE、UCM_DAILY_IMAGE、UCM_TEST_NPU、UCM_MODEL，Mooncake 组补 UCM_MOONCAKE_CONFIG。观察 write 和 readback 下的 io.json、observations.json 与 test-report.json。缺少运行时指标或插件初始化记录时检查具体镜像，禁止用普通推理成功替代。
