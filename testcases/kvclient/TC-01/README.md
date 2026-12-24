# TC-01 · DeepSeek-V4.1-Flash 缓存写入与重启回读

vLLM-Ascend → UCM → KV Client → FAKE。缓存方式为非逐层（整 Block）。

本组默认停用。对照 [DeepSeek 模型配置](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash/raw/main/config.json)，文字部分 `text_config` 为 `deepseek_v41_text`，40 层、隐藏维度 5120。勿将视觉编码器的层数作为文字层数。[vLLM-Ascend 的部署示例](https://docs.vllm.ai/projects/ascend/zh-cn/v0.34.0rc/tutorials/models/DeepSeek-V4.1-Flash.html)有明确的硬件与量化条件，不据此认定 A2 单机八卡可运行。

## A5 单机准备

**2026-12-23 进度**　A5 Nightly 已包含 vLLM 的 UCM Connector 和 KV Client FAKE 库。TC-01 仍需适配启动参数、镜像和缓存命名空间，当前可预览，尚未在 A5 上验收。沿用 TC-02 的站点，保持每日清单不变。

| 条件 | 已知信息和核对方法 |
|---|---|
| 模型 | 现场提供的根目录为 `/home/models/DeepSeek-V4.1-Flash/`。检查 `config.json`、分词器、权重索引及所有分片。若文件位于下级目录，在 `/etc/ucm-daily/nightly.json` 的 `models["DeepSeek-V4.1-Flash"]` 填实际目录，容器内只读挂载到 `/models/daily`。 |
| 引擎和镜像 | 宿主机提供驱动、Docker、模型和资源。vLLM 与 vLLM-Ascend 由镜像提供。核实支持 DeepSeek 的基础镜像，在 [plain 构建分支](../../../scripts/build-daily-image.sh#L30-L38)准备看护镜像，固定 `images.vllm` 的完整 ID。当前 [镜像预检](../../../scripts/daily/images.py#L117-L130) 会拒绝直接使用带 `swiglu_recipe` 标签的 TC-02 镜像。 |
| 资源与启动 | 现场参考为单机 8 张 950PR，DP8、TP1、专家并行、V2、`deepseek_v4_fp8`、`deepseek_v41`、Block 128。核对 Engram 的 CPU 卸载、DP 共享、主机内存与共享内存。先在不接 UCM 的情况下用同一镜像验证推理。参考 [v0.30.0 指南](https://docs.vllm.ai/projects/ascend/en/v0.30.0/tutorials/models/DeepSeek-V4.1-Flash.html) 和 [950PR 单机说明](https://docs.vllm.ai/projects/ascend/en/latest/tutorials/models/DeepSeek-V4.1-Flash.html)，实际参数以现场版本为准。 |
| 框架差距 | 当前 [设备校验](../../../tasks/daily/case_config.py#L23-L30) 要求 TP 等于卡数，[引擎适配器](../../../tasks/daily/engine_adapters.py)未支持该量化和 DP 参数。需要补充并行拓扑、参数组装和对应验收后再运行。仅设置模型目录无法解决。 |
| UCM 整块回读 | `use_layerwise: false`。实际走 FAWA 双存储时，[官方同版示例](https://github.com/ModelEngine-Group/unified-cache-management/blob/eb325cc539097468a2382c3ffca08f1f578a740c/examples/ucm_config_asu.yaml#L26-L34)使用字符串映射 `kv_ns_ids: {fa: "100", wa: "101"}`，必须匹配实际后缀。旧资料中的数字列表会被拒绝。按环境生成映射，保留 TC-02 单命名空间。 |

在已装 A5 站点用 `python3 /opt/inference-regression/daily.py plan --case TC-01` 预览。预览不会加载模型。完成上述适配后才在 Nightly 站点做单组预检和试跑，分别核对写入 5 项和回读 6 项。下文指定 rc16 的命令只用于历史版本对照。

## 如何运行和判定

1. 保持[每日清单](../suite.yaml)不变。按[运行说明](../../README.md)准备 `images.vllm` 的固定镜像和权重目录。在已安装站点用 `python3 daily.py replay 0.1.0rc16 --case TC-01 --check` 预检，确认具备资源后去掉 `--check` 试跑。
2. 核对本轮Wheel 及其源码版本，安装后启动引擎。使用[固定问答](../../common/datasets/workshop.json)发起首次请求。检查 UCM 整块保存回调和写入字节增量。
3. 保留 FAKE 文件，重启引擎后重放同一请求。检查整块回读回调、外部命中 token 和加载字节增量。
4. 两次最终回答均需匹配参考答案之一，读写无相关错误。回读必须观察到本轮新建文件的实际读取。公共条件见[场景](../../common/scenarios/cache_restart_readback.yaml)，本组额外检查见 [case.yaml](case.yaml) 的 acceptance。
5. 对照两阶段的 test-report.json、observations.json 和 io.json 检查结果。缺失必要证据记未完成，已取得的业务断言不通过记失败。

在站点运行 `python3 daily.py report --verify` 核对本次归档。与另一组一起预检可使用 `python3 daily.py replay 0.1.0rc16 --group kvclient/ucm-next --check`。每组独立通过后再改每日清单。
