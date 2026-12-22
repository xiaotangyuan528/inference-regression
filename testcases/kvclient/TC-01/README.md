# TC-01 · DeepSeek-V4.1-Flash 缓存写入与重启回读

vLLM-Ascend → UCM → KV Client → FAKE。缓存方式为非逐层（整 Block）。

本组默认停用。对照 [DeepSeek 模型配置](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash/raw/main/config.json)，文字部分 `text_config` 为 `deepseek_v41_text`，40 层、隐藏维度 5120。勿将视觉编码器的层数作为文字层数。[vLLM-Ascend 的部署示例](https://docs.vllm.ai/projects/ascend/zh-cn/v0.34.0rc/tutorials/models/DeepSeek-V4.1-Flash.html)有明确的硬件与量化条件，不据此认定 A2 单机八卡可运行。

## 如何运行和判定

1. 保持[每日清单](../suite.yaml)不变。按[运行说明](../../README.md)准备 `images.vllm` 的固定镜像和权重目录。在已安装站点用 `python3 daily.py replay 0.1.0rc16 --case TC-01 --check` 预检，确认具备资源后去掉 `--check` 试跑。
2. 核对本轮Wheel 及其源码版本，安装后启动引擎。使用[固定问答](../../common/datasets/workshop.json)发起首次请求。检查 UCM 整块保存回调和写入字节增量。
3. 保留 FAKE 文件，重启引擎后重放同一请求。检查整块回读回调、外部命中 token 和加载字节增量。
4. 两次最终回答均需匹配参考答案之一，读写无相关错误。回读必须观察到本轮新建文件的实际读取。公共条件见[场景](../../common/scenarios/cache_restart_readback.yaml)，本组额外检查见 [case.yaml](case.yaml) 的 acceptance。
5. 对照两阶段的 test-report.json、observations.json 和 io.json 检查结果。缺失必要证据记未完成，已取得的业务断言不通过记失败。

在站点运行 `python3 daily.py report --verify` 核对本次归档。与另一组一起预检可使用 `python3 daily.py replay 0.1.0rc16 --group kvclient/ucm-next --check`。每组独立通过后再改每日清单。
