# A2 单机权重与四组每日看护

2026-12-30 · [回到设计和进展](daily-harness-design.md) · [首批用例](../testcases/kvclient/suite.yaml) · [模型独立探测](a2-model-probe.md)

**[A2 正式站点](../config/a2-site.json)按 TC-01 → TC-02 → TC-03 → TC-04 串行运行。** 四组均用 Script、共享卡、FAKE。前两组复用当天的 A2 Nightly Wheel，后两组复用固定 Mooncake 插件，各自管理 Master。TC-05 不在清单内。以下权重和镜像组合已做离线模拟，仍需上机确认。

## 四组候选配置

用户提供的《昇腾 A2 单机运行 GLM-5.2 真实权重》记录了 8 张 910B3，单卡可见 60.96 GiB。该次验证使用 GLM-5.2 W4A8C8，TP8、专家并行，显存比例 0.91，每卡权重约 46.89 GiB。试跑仍要按本轮启动参数测量最紧张的卡。不能把先前的 7.85 GiB KV Cache 余量外推到其他模型。

| 用例 | 绑定与验收要求 | 需要在 A2 实测的内容 |
|---|---|---|
| TC-01 | [vLLM-Ascend 与 UCM](../environments/profiles/a2/profile.deepseek-v41-ucm-w4a8.yaml)，DeepSeek-V4.1-Flash 混合 W4A8，TP8、DP1、专家并行，整块写入与重启回读 | 目标镜像支持 Engram CPU 卸载。主机 `MemAvailable` 暂定至少 192 GiB，Docker 配置和容器内 `/dev/shm` 容量均至少 32 GiB。两项是试跑下限，仍需实测宿主机加载峰值 |
| TC-02 | [原 MiniMax-M2.7 W8A8 QuaRot](../environments/profiles/a2/profile.minimax-w8a8-tp8.yaml)，TP8、逐层读写 | 保留 58000 MiB 空闲门槛和 0.85 显存比例。新候选的主机内存要求不影响本组 |
| TC-03 | [vLLM-Ascend 与 Mooncake](../environments/profiles/a2/profile.glm-flash-mooncake-w4a8.yaml)，GLM-5.3-Flash 混合 W4A8，TP4、专家并行、上下文 16384 | 验证逐层传输、外部命中和回读。仅有 bulk 的结果不能验收这一组 |
| TC-04 | [SGLang 与 Mooncake](../environments/profiles/a2/profile.deepseek-v41-mooncake-w4a8.yaml)，同一 DeepSeek 模型，单独指定镜像和权重，保留 External Linker 的 `direct_prefetch` | 先确认镜像原生支持此导出、Engram 的放置、注意力后端和预取证据。A5 FP8 的通过记录不覆盖 A2 W4A8。未引入 vLLM 专用卸载参数或 HiCache 回退 |

[MiniMax 部署表](https://docs.vllm.ai/projects/ascend/en/v0.27.1rc/tutorials/models/MiniMax-M2.html)列出 MiniMax-M2.7 W8A8 QuaRot 的单台 A2 八卡方案。[DeepSeek 的 vLLM-Ascend 指南](https://docs.vllm.ai/projects/ascend/en/latest/tutorials/models/DeepSeek-V4.1-Flash.html)给出的 A2 配置使用两台服务器，[SGLang 单机指南](https://docs.sglang.io/docs/hardware-platforms/ascend-npus/model-deployment/tutorials/deepseek_v4.1_flash)覆盖 A3 和 A5。TC-01 和 TC-04 的单机配置均为待验证方案。

TC-03 参考上传材料中另一台机器 TP4、专家并行、每卡约 40.42 GiB 的 bulk 结果选择卡数。[vLLM-Ascend 混合注意力指南](https://docs.vllm.ai/projects/ascend/en/v0.30.0/user_guide/feature_guide/mooncake_hybrid_attention.html)规定使用 MambaSpec 时需要 align。[GLM-5.3-Flash 指南](https://docs.vllm.ai/projects/ascend/en/v0.34.0rc/tutorials/models/GLM5.3-Flash.html)说明了该模型线性注意力状态的要求。A2 试跑显式启用前缀缓存、分块预填充及 `--mamba-cache-mode align`，核验 Mooncake 逐层范围读写、提交及外部命中。目标镜像仍需验证混合分组和 range/session API。

[A2 环境](../environments/a2.yaml)的 `modelslim-w4a8-daily` 按模型、引擎与连接器选择配置。TC-02 复用原有 W8A8 绑定。旧的 `modelslim-w4a8` 通过 `trial_of` 复用同一组配置，仍然只允许试跑。未指定配置集的旧站点继续使用原绑定。

在 Linux 仓库根目录执行以下两条命令。第一条只预览，第二条需权重已就位，仅读取已启用的四组。`--enabled` 与批次预检都要求挂载目录直接包含 `config.json`。若权重位于 `vendor/revision-1`，请把路径配置到该子目录。省略 `--enabled` 时按整个套件盘点，允许在默认路径下发现快照，并包含尚未选入的 TC-05。

```bash
python3 daily.py plan --config config/a2-site.json
python3 scripts/daily/inspect_models.py a2 --site config/a2-site.json --enabled
```

在站点副本中把 `images` 下各别名绑定到目标机实际验证过的完整 `sha256:…` 镜像 ID。按下表核对默认模型目录。更改目录时，前三组填 `models` 下的模型名，TC-04 单独填 `checkpoints.deepseek-v41-sglang-w4a8`。使用本机配置检查时，把上面两条命令中的模板路径替换为同一份站点文件。

| 用例 | 镜像别名 | 默认权重目录 |
|---|---|---|
| TC-01 | `deepseek-v41-ucm-w4a8` | `/data/models/DeepSeek-V4.1-Flash-w4a8` |
| TC-02 | `minimax` | `/data/models/MiniMax-M2.7-w8a8-QuaRot` |
| TC-03 | `glm-flash-mooncake-w4a8` | `/data/models/GLM-5.3-Flash-w4a8` |
| TC-04 | `sglang-mooncake-w4a8` | `/data/models/DeepSeek-V4.1-Flash-sglang-w4a8` |

独立联调仍可用 `python3 scripts/daily/manual_batch.py config/trials/a2-modelslim.json --plan`。准备带绑定的[试跑清单](../config/trials/a2-modelslim.json)副本后再用 `--run`。试跑不补包、不发布、不发通知，安装和定时入口均拒绝将它当作正式配置。

若现场仍有资料中的 `/mnt/model/DeepSeek-V4.1-Flash-1017-w4a8`，先在副本的 `models` 中将 `DeepSeek-V4.1-Flash` 指向该目录并检查 TC-01。TC-04 仅在 SGLang 镜像确认支持该导出时才将自己的 `checkpoints` 路径指向同一目录。可在副本的 `enabled_cases` 中只保留本次需要验证的组，避免重复下载权重。三组 W4A8 均保留原模型，不能以其他型号的单机结果代替本组验收。

## 离线联验

### 2026-12-30　A2 正式四组

代码 `7bbea5f`。隔离环境读取每日服务入口，模拟定时触发和设备，按存档回放 A2 Nightly `20261229001`（Run `52423721420`）和 Mooncake `0.1.0rc4`。实际执行选包校验、编排、进程重启、写入和回读断言、资源核对及归档复核。模型、NPU 和目标引擎使用替身，生产网关和真实 systemd 调度未接入。

| 场景 | 批次 | 复核结果 |
|---|---|---|
| 正式 Script | `batch.1yxkip1z` | 按指派顺序执行，未调用模型网关。四组写入和回读分别通过 5+6、4+6、4+5、4+5 项，共 39/39 |
| 切换 DSH | `batch.vpvcanlo` | 使用本地回环网关，4 组共 28 次决策，39/39 项功能断言通过 |
| 旧试跑和旧单组 | `batch.n4n3wf1i`、`batch.gfkj49dr` | 四组试跑保留试跑身份，单组仍只执行 TC-02。将试跑配置用于正式定时会被拒绝 |
| 手动选组和 AISBench 联合配置 | `batch.m53jh9kx`、`batch.ihfry2kp` | 单次选组按试跑处理。联合配置的功能、FAKE 外部缓存和 HBM 测量分别通过，复用一次引擎重启 |

两种编排模式均核对写入和回读使用不同进程、缓存对象键和内容摘要一致、两个 Master 分别启动和清理。破坏任一制品，另一种制品的两组仍运行。TC-01 主机内存低于下限或缺 Engram、TC-04 缺镜像、TC-03 缺逐层提交或只传一层、TC-04 缺预取证据时，对应用例未通过，整批退出 2。归档可复核不代表业务通过。

### 2026-12-29　旧单组与独立试跑

2026-12-29 在代码 `236d3c7` 上完成两份独立复核。两个工作区共 333 个文件的内容和模式一致。下列批次号仅用于定位本次离线证据，现场请以本机 `BATCH_REPORT` 为准。

| 验证入口 | 批次 | 结果 |
|---|---|---|
| A2 默认模拟定时 | `batch.4of28ka9` | 只运行 TC-02，写入 4/4、重启回读 6/6 |
| 候选手动 Script | `batch.q5tv9ana` | 四组按清单顺序，写入和回读共 39/39，四组释放均有记录 |
| 候选手动 DSH | `batch.hc2t70p9` | 通过控制器显式选择 DSH，逐步完成 28 次决策，四组共 39/39。`manual_batch.py` 仍仅接受 Script |
| A2 联合配置 | `batch.m6y8p647` | TC-02 的功能、外部缓存及 HBM 两种性能场景均完成，共用一次重启 |
| 独立复核 | `batch.1l8ara1t`、`batch.qtz7m_zu` | 默认 TC-02 及四组 Script 均符合预期。48 个场景覆盖制品隔离、资源交接、Master 退出、回答错误和误用定时入口 |

第一轮使用 Linux x86_64 隔离容器、真实控制器、Script 与 DSH CLI、本地回环网关和 AISBench 客户端。制品接口回放 A2 Nightly `20261229001`（Run `52423721420`）和 Mooncake `0.1.0rc4`，未触发构建。独立复核另用多版本制品替身。两轮均模拟定时触发、设备、目标容器和推理服务。没有真实 NPU 推理、ARM64 插件执行、生产网关或盘框性能结论。

两次引擎启动分别核对模型挂载、并行度、量化、上下文及缓存开关。四组功能模拟均核对不同进程和同一对象的键及内容摘要。损坏 Wheel 时两组 Mooncake 仍通过，损坏插件时两组 Wheel 仍通过。TC-03 仅有 bulk 或缺少逐层提交、TC-04 缺直接预取证据均未放行。DSH 缺少网关密钥的 `batch.bpyfy8o8` 退出 2，没有执行用例或改走 Script。

`report --verify` 输出 `verified` 表示相应归档校验完成。它允许业务失败，也不覆盖所有原始日志的完整性。正式定时批次另用 `daily.py report --batch <批次号> --verify --service` 核对业务日期、非试跑标识、预期组与运行顺序、`caseStatus=passed`、功能和资源证据、服务退出码及两份日志。通知送达与发布分别核验。

## 公开文件核对

2026-12-29 读取公开仓库的配置、量化描述、索引、所有索引分片和独立 QuaRot 文件的文件头。按文件清单及 HTTP 返回长度核对物理大小。逻辑大小按索引指定的张量数据区求和，同名权重只计一次。两种口径均不包含索引外的 QuaRot 辅助文件。

| 候选 | 索引文件数 | 索引张量数 | 文件合计 | 逻辑张量合计 |
|---|---:|---:|---:|---:|
| [macdoor GLM-5.3-Flash-w4a8](https://modelscope.cn/models/macdoor/GLM-5.3-Flash-w4a8) | 48 | 150,505 | 168.09 GiB | 168.07 GiB |
| [Eco-Tech DeepSeek-V4.1-Flash-1017-w4a8](https://modelscope.cn/models/Eco-Tech/DeepSeek-V4.1-Flash-1017-w4a8) | 85 | 187,076 | 492.36 GiB | 491.75 GiB |
| [gpuworks DeepSeek-V4.1-Flash-1214-w4a8-Ascend](https://modelscope.cn/models/gpuworks/DeepSeek-V4.1-Flash-1214-w4a8-Ascend) | 85 | 187,076 | 492.36 GiB | 491.75 GiB |

三份导出的量化摘要都写着 `W8A8_DYNAMIC`。实际主模型的路由专家使用 `W4A8_DYNAMIC`。框架按语言模型的层、专家及投影逐一核对，检查索引、张量类型、形状、字节范围和附属文件。可用索引 SHA-256 区分本次样本。

- GLM 的索引摘要为 `9fa69fc16df89e1cd1028eb8547f64d628d3a5cfa0caf09a24069adeb9738603`。
- DeepSeek 1017 的索引摘要为 `112d49737a0ef33105626ffbc47fbc48cf38f463b51ac28cef4bf21f34a75795`。
- DeepSeek 1214 的索引摘要为 `a836cb581dcaa78b9b8e47ab9c14ab134c4931b35a3e1abfb7ffb81dfa7198c4`。

DeepSeek 索引里的 `metadata.total_size` 折算为 302.92 GiB，恰好缺少两个 INT8 Engram 嵌入及缩放表的 188.83 GiB。若这些张量都常驻 HBM，491.75 GiB 已超过参考机器可见的 487.68 GiB。只把其余部分均摊到八卡约 37.86 GiB/卡，尚未计入通信、激活、复制、量化转换和 KV Cache。TC-01 的 CPU 卸载策略和 TC-04 的原生加载能力必须分别验证。存储文件与引擎实际驻留量可有较大差异。

先核对已有 1017 目录。公开的 [1017 文件清单](https://modelscope.cn/api/v1/models/Eco-Tech/DeepSeek-V4.1-Flash-1017-w4a8/repo/files?Revision=4fbbf8c78aeed000add9765003bd842099844006&Recursive=true) 共 95 个文件、528,805,292,902 字节，与上传材料的文件数和总字节数相符。该材料记录的是双机预检，未证明单机能启动，也未提供全量文件摘要供逐一比对。1017 和 [1214](https://modelscope.cn/api/v1/models/gpuworks/DeepSeek-V4.1-Flash-1214-w4a8-Ascend/repo/files?Revision=a1a25d6c0b574e6ee637a89576059fc7ae786219&Recursive=true) 的模型配置与量化描述相同，分片索引不同。应在各自目录内独立验收，不可混用分片。

两份 DeepSeek 导出的第 1、14 层各有三个 Engram 张量同时出现在编号分片和独立分片中。每份都按独立文件的头和偏移，从各自的编号分片读取对应的 629,309,440 字节，重建两个独立分片。所得 SHA-256 均与对应的发布清单一致。复核使用真实元数据与重复区间，其他数据区按文件长度稀疏占位，没有下载或检验全部权重内容。

| 版本 | 文件 | 核对得到的 SHA-256 |
|---|---|---|
| 1017 | `quant_model_weights-engram-extra-1.safetensors` | `526196f66ed5c2f661daa42f6a011dc04acb87f89afa3e24376a5493aab6dffd` |
| 1017 | `quant_model_weights-engram-extra-14.safetensors` | `966d5ac542d642bb00c9de71c49d5d33fac0c256cbe0e1efd24c77cc967459c1` |
| 1214 | `quant_model_weights-engram-extra-1.safetensors` | `3523fc563a15e0f73494886facc650aa2aec5440c21212fad36977dc94e9405f` |
| 1214 | `quant_model_weights-engram-extra-14.safetensors` | `85d8bf6bcafa376f4b3f14c0c9df2c25631451767b9bf62e24c2976e5f547107` |

新格式明确允许校验冗余副本。[分片检查](../tasks/daily/safetensor_files.py)要求每个索引键在指定文件中存在。碰到同名副本时，逐个核对类型、形状、长度和全部内容，每次最多比较 1 MiB。未知张量、重复 JSON 键、校验中分片变化、短读或内容不同均会阻断该用例。归档保存比对明细及摘要。普通张量只核对描述、索引和文件头，部署时仍需按可信来源校验整包。该检查不能证明引擎会正确处理相同张量的多次加载。

## 2026-12-21 的其他候选

以下是历史调研，未选入本次试跑。尤其要区分根目录和单独导出 Engram 的两种打包方式。

基准为单机 8 张 910B3，每卡标称 64 GiB，总计 512 GiB。下表按相同模型比较公开候选，未改用小模型、草稿权重或其他引擎。文件体积取自 ModelScope 文件清单，按字节数除以 2³⁰ 计量。配方作者报告的 GB 单独保留。仅核对公开配置、文件清单与部署说明，未下载完整权重。

| 用例与验证路径 | 可优先研究的权重 | 证据和限制 | 下一步 |
|---|---|---|---|
| [TC-03](../testcases/kvclient/TC-03/case.yaml) · vLLM-Ascend、Mooncake、GLM-5.3-Flash、逐层 | [混合 W4A8](https://modelscope.cn/models/japanufo/glm-5.3-flash-w4a8-Ascend-Mixed) 根目录张量约 281.68 GiB，发布者记录 910B 八卡起服 | 74 个编号分片齐全，但[文件清单](https://modelscope.cn/api/v1/models/japanufo/glm-5.3-flash-w4a8-Ascend-Mixed/repo/files?Revision=master&Recursive=true)未列出模型分片索引和量化描述。当前多分片预检会拦截 | 优先向提供方取得完整配套版本。若拿不到，再做下方 W8A8 备选的独立推理。通过后验证 Mooncake 插件与逐层读写 |
| [TC-01](../testcases/kvclient/TC-01/case.yaml) · vLLM-Ascend、UCM、DeepSeek-V4.1-Flash、整 Block | [1214 版 W4A8 加 INT8 Engram](https://modelscope.cn/models/x0ken0/DeepSeek-V4.1-Flash-1214-w4a8-Ascend)，根目录张量约 283.55 GiB，另有约 206.00 GiB Engram | 发布者记录 910B3 八卡 TP8 和 DSpark 推理。需配套运行时与额外存储。常规 [vLLM-Ascend 指南](https://docs.vllm.ai/projects/ascend/en/latest/tutorials/models/DeepSeek-V4.1-Flash.html)给出的 A2 W4A8 混部为两台八卡 | 先核对 DSpark、Engram 支持和主机内存。配套版本验证成功后，再验证 UCM 外部命中和 KV Client 加载 |
| [TC-04](../testcases/kvclient/TC-04/case.yaml) · SGLang、Mooncake、DeepSeek-V4.1-Flash、整 Block | 先评估 TC-01 的同一基础模型与权重格式 | [SGLang 昇腾指南](https://docs.sglang.io/docs/hardware-platforms/ascend-npus/model-deployment/tutorials/deepseek_v4.1_flash)给出 A3 十六卡和 950PR/DT 八卡环境。不能从 vLLM 的单机案例推断 SGLang 兼容 | 先确认目标 SGLang 能加载该量化格式、Engram 与注意力后端，再安排 A2 试跑。若硬件受限，优先在 950 系列做 SGLang 预研 |
| [TC-05](../testcases/kvclient/TC-05/case.yaml) · SGLang、UCM、GLM-5.3、集中写入及逐层加载 | [W4A8C8 量化配方](https://gitcode.com/zainlau/glm-5.3-w4a8c8-recipe)作者报告产物 360.65 GB | 前者为 910B3 八卡上的 vLLM-Ascend 配方。另有 [W4A8](https://modelscope.cn/models/Apsara-Stack/GLM-5.3-W4A8) 根目录张量约 363.60 GiB，配置标记 `mixed_precision_w4`，不能直接按 ModelSlim 使用 | 先确认 SGLang 能识别选定的量化格式及 KV 数据布局。GLM-5.2 的运行结果单独留存，不能替代本组 |

### 这些历史候选的注意事项

- **GLM-5.3-Flash**　[Eco-Tech W8A8](https://modelscope.cn/models/Eco-Tech/GLM-5.3-Flash-w8a8) 的[文件清单](https://modelscope.cn/api/v1/models/Eco-Tech/GLM-5.3-Flash-w8a8/repo/files?Revision=master&Recursive=true)有索引和量化描述，根目录张量约 308.88 GiB。这个版本可以先用[现有 flash8 探测器](a2-model-probe.md)检查。模型卡采用 A3，[官方 v0.30.0 示例](https://docs.vllm.ai/projects/ascend/zh-cn/v0.30.0/tutorials/models/GLM5.3-Flash.html)在 A2 使用双机。单机能力仍需验证。
- **DeepSeek-V4.1-Flash**　[1214 版文件清单](https://modelscope.cn/api/v1/models/x0ken0/DeepSeek-V4.1-Flash-1214-w4a8-Ascend/repo/files?Revision=master&Recursive=true)中包含两组共 12 个 Engram 分片，合计 183.11 GiB，另有两张缩放表约 22.89 GiB。全部文件约 489.68 GiB。若在原目录重组并保留原分片，需再预留约 183.11 GiB 和临时空间。不能把根目录体积当作整包体积，也不能假定全部文件常驻 HBM。
- **GLM-5.3**　[Eco-Tech W8A8C8 的文件清单](https://modelscope.cn/api/v1/models/Eco-Tech/GLM-5.3-w8a8c8/repo/files?Revision=master&Recursive=true)中根目录张量约 711.57 GiB，超过八卡标称容量。按全量加载到 HBM 的路径，不优先采用。

## 接入前的检查顺序

1. 按实际权重版本核对模型类型、编号分片、分片索引、量化描述及所需的附加数据。核实运行时支持后再下载大文件。保留来源、修订、文件摘要及镜像完整 ID。
2. 固定引擎和权重，只跑最小推理，记录各卡实际权重占用、峰值和可用 KV Cache。短请求可以减少缓存需求，但不会减少常驻权重。即使所有文件小于 512 GiB，也可能有个别卡内存不足。
3. 复用同一引擎配置接入对应的 Connector、KV Client 和 FAKE。冷启动与重启回读分别校验回答，核对本轮写入、外部命中、实际读取和加载完成。逐层模式按用例补齐证据。
4. 已有适配能力可由用例目录配置。对新量化格式，先补[权重校验](../tasks/daily/checkpoints.py)、[引擎参数](../tasks/daily/engine_adapters.py)及回归，禁止只改目录名或跳过索引检查。逐组上机通过后再启用四组正式定时。

以上历史候选保留作对照。模型仓库的 master 清单会变化，部署时应按选定修订重新核实文件。
