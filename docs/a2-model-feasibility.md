# 除 TC-02 外四组用例的 A2 单机权重选择

2026-12-21 · [回到设计和进展](daily-harness-design.md) · [首批用例](../testcases/kvclient/suite.yaml) · [模型独立探测](a2-model-probe.md)

**建议在 TC-02 后先验证 TC-03，再评估 TC-01。** TC-04 与 TC-05 都用 SGLang，要单独核对引擎、权重格式和 KV Client 路径。现有证据不足以把这四组直接加入定时任务。每日清单仍只打开 TC-02。

## 选择与依据

基准为单机 8 张 910B3，每卡标称 64 GiB，总计 512 GiB。下表按相同模型比较公开候选，未改用小模型、草稿权重或其他引擎。文件体积取自 ModelScope 文件清单，按字节数除以 2³⁰ 计量。配方作者报告的 GB 单独保留。仅核对公开配置、文件清单与部署说明，未下载完整权重。

| 用例与验证路径 | 可优先研究的权重 | 证据和限制 | 下一步 |
|---|---|---|---|
| [TC-03](../testcases/kvclient/TC-03/case.yaml) · vLLM-Ascend、Mooncake、GLM-5.3-Flash、逐层 | [混合 W4A8](https://modelscope.cn/models/japanufo/glm-5.3-flash-w4a8-Ascend-Mixed) 根目录张量约 281.68 GiB，发布者记录 910B 八卡起服 | 74 个编号分片齐全，但[文件清单](https://modelscope.cn/api/v1/models/japanufo/glm-5.3-flash-w4a8-Ascend-Mixed/repo/files?Revision=master&Recursive=true)未列出模型分片索引和量化描述。当前多分片预检会拦截 | 优先向提供方取得完整配套版本。若拿不到，再做下方 W8A8 备选的独立推理。通过后验证 Mooncake 插件与逐层读写 |
| [TC-01](../testcases/kvclient/TC-01/case.yaml) · vLLM-Ascend、UCM、DeepSeek-V4.1-Flash、整 Block | [1214 版 W4A8 加 INT8 Engram](https://modelscope.cn/models/x0ken0/DeepSeek-V4.1-Flash-1214-w4a8-Ascend)，根目录张量约 283.55 GiB，另有约 206.00 GiB Engram | 发布者记录 910B3 八卡 TP8 和 DSpark 推理。需配套运行时与额外存储。常规 [vLLM-Ascend 指南](https://docs.vllm.ai/projects/ascend/en/latest/tutorials/models/DeepSeek-V4.1-Flash.html)给出的 A2 W4A8 混部为两台八卡 | 先核对 DSpark、Engram 支持和主机内存。配套版本验证成功后，再验证 UCM 外部命中和 KV Client 加载 |
| [TC-04](../testcases/kvclient/TC-04/case.yaml) · SGLang、Mooncake、DeepSeek-V4.1-Flash、整 Block | 先评估 TC-01 的同一基础模型与权重格式 | [SGLang 昇腾指南](https://docs.sglang.io/docs/hardware-platforms/ascend-npus/model-deployment/tutorials/deepseek_v4.1_flash)给出 A3 十六卡和 950PR/DT 八卡环境。不能从 vLLM 的单机案例推断 SGLang 兼容 | 先确认目标 SGLang 能加载该量化格式、Engram 与注意力后端，再安排 A2 试跑。若硬件受限，优先在 950 系列做 SGLang 预研 |
| [TC-05](../testcases/kvclient/TC-05/case.yaml) · SGLang、UCM、GLM-5.3、集中写入及逐层加载 | [W4A8C8 量化配方](https://gitcode.com/zainlau/glm-5.3-w4a8c8-recipe)作者报告产物 360.65 GB | 前者为 910B3 八卡上的 vLLM-Ascend 配方。另有 [W4A8](https://modelscope.cn/models/Apsara-Stack/GLM-5.3-W4A8) 根目录张量约 363.60 GiB，配置标记 `mixed_precision_w4`，不能直接按 ModelSlim 使用 | 先确认 SGLang 能识别选定的量化格式及 KV 数据布局。GLM-5.2 的运行结果单独留存，不能替代本组 |

## 哪些文件影响判断

- **GLM-5.3-Flash**　[Eco-Tech W8A8](https://modelscope.cn/models/Eco-Tech/GLM-5.3-Flash-w8a8) 的[文件清单](https://modelscope.cn/api/v1/models/Eco-Tech/GLM-5.3-Flash-w8a8/repo/files?Revision=master&Recursive=true)有索引和量化描述，根目录张量约 308.88 GiB。这个版本可以先用[现有 flash8 探测器](a2-model-probe.md)检查。模型卡采用 A3，[官方 v0.30.0 示例](https://docs.vllm.ai/projects/ascend/zh-cn/v0.30.0/tutorials/models/GLM5.3-Flash.html)在 A2 使用双机。单机能力仍需验证。
- **DeepSeek-V4.1-Flash**　[1214 版文件清单](https://modelscope.cn/api/v1/models/x0ken0/DeepSeek-V4.1-Flash-1214-w4a8-Ascend/repo/files?Revision=master&Recursive=true)中包含两组共 12 个 Engram 分片，合计 183.11 GiB，另有两张缩放表约 22.89 GiB。全部文件约 489.68 GiB。若在原目录重组并保留原分片，需再预留约 183.11 GiB 和临时空间。不能把根目录体积当作整包体积，也不能假定全部文件常驻 HBM。
- **GLM-5.3**　[Eco-Tech W8A8C8 的文件清单](https://modelscope.cn/api/v1/models/Eco-Tech/GLM-5.3-w8a8c8/repo/files?Revision=master&Recursive=true)中根目录张量约 711.57 GiB，超过八卡标称容量。按全量加载到 HBM 的路径，不优先采用。

## 接入前的检查顺序

1. 按实际权重版本核对模型类型、编号分片、分片索引、量化描述及所需的附加数据。核实运行时支持后再下载大文件。保留来源、修订、文件摘要及镜像完整 ID。
2. 固定引擎和权重，只跑最小推理，记录各卡实际权重占用、峰值和可用 KV Cache。短请求可以减少缓存需求，但不会减少常驻权重。即使所有文件小于 512 GiB，也可能有个别卡内存不足。
3. 复用同一引擎配置接入对应的 Connector、KV Client 和 FAKE。冷启动与重启回读分别校验回答，核对本轮写入、外部命中、实际读取和加载完成。逐层模式按用例补齐证据。
4. 已有适配能力可由用例目录配置。对新量化格式，先补[权重校验](../tasks/daily/checkpoints.py)、[引擎参数](../tasks/daily/engine_adapters.py)及回归，禁止只改目录名或跳过索引检查。逐组通过后才修改每日清单。

本次调查只追加候选和风险记录，不自动下载模型、不变更正式任务。ModelScope 的 master 清单会变化，部署时应重新核实实际文件。
