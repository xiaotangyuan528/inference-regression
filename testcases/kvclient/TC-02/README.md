# TC-02 · MiniMax-M2.7 缓存写入与重启回读

vLLM-Ascend → UCM → KV Client → FAKE。缓存方式为逐层。

## 权重和硬件

默认读取 `/data/models/MiniMax-M2.7-w8a8-QuaRot`。已有站点按[升级说明](../../../docs/tc02-download.md)传入 `--model` 切换目录，模型请求名仍为 `MiniMax-M2.7`。使用 8 张站点分配的物理卡，容器内映射为 0 至 7。卡数不足时报告未完成，不降为 TP4。

采用[昇腾 A2 的 W8A8 部署方式](https://docs.vllm.ai/projects/ascend/en/v0.23.0/tutorials/models/MiniMax-M2.html)，仅用主模型。写入和回读两次启动均检查 `--quantization ascend`、`--tensor-parallel-size 8`、`--enable-expert-parallel` 和站点显存预算。报告记录量化描述的 SHA-256。FP8、W8A8C8 和 EAGLE 目录不能替代本配置的权重。

## 如何运行和判定

1. 在 [套件清单](../suite.yaml) 选择本用例。按[运行说明](../../README.md)检查计划和固定镜像，使用同一个每日服务启动。本用例使用 MiniMax-M2.7 W8A8-QuaRot 权重、8 张卡、TP8 和专家并行。
2. 核对本轮Wheel 及其源码版本，安装后启动引擎。使用[固定问答](../../common/datasets/workshop.json)发起首次请求。检查 KV Client 写入与逐层保存指标，并核对本轮 FAKE 文件。
3. 保留 FAKE 文件，重启引擎后重放同一请求。检查外部命中、KV Client 加载及逐层等待完成指标。
4. 两次最终回答均需匹配参考答案之一，读写无相关错误。回读必须观察到本轮新建文件的实际读取。公共条件见[场景](../../common/scenarios/cache_restart_readback.yaml)，本组额外检查见 [case.yaml](case.yaml) 的 acceptance。
5. 对照两阶段的 test-report.json、observations.json 和 io.json 检查结果。缺失必要证据记未完成，已取得的业务断言不通过记失败。
