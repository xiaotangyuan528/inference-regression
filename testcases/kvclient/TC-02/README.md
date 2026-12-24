# TC-02 · MiniMax-M2.7 缓存写入与重启回读

vLLM-Ascend → UCM → KV Client → FAKE。缓存方式为逐层。

## 权重和硬件

使用 `MiniMax-M2.7-w8a8-QuaRot` 主模型，模型请求名为 `MiniMax-M2.7`。两次启动均使用 `--quantization ascend`、TP8 和本批显存预算，核对权重量化描述摘要，容器内卡号为 0 至 7。FP8、W8A8C8 和 EAGLE 目录不适用于本配置。

| 环境 | 默认模型根目录 | 引擎配置 |
|---|---|---|
| A5 950PR | `/home/models` | [A5 配置](../../../environments/profiles/a5/profile.minimax-w8a8-tp8.yaml)关闭专家并行和融合 GMM 路径。详见 [A5 联调说明](../../../docs/tc02-a5-nightly.md)。 |
| A2 | `/data/models` | [A2 配置](../../../environments/profiles/a2/profile.minimax-w8a8-tp8.yaml)开启专家并行。 |

迁移已安装站点的权重目录时，按[升级说明](../../../docs/tc02-download.md)传入 `--model`。

## 如何运行和判定

1. 在[套件清单](../suite.yaml)选择本用例。按[运行说明](../../README.md)检查环境、模型、TP8 及镜像 ID。专家并行按上表的环境配置核对。
2. 核对本轮Wheel 及其源码版本，安装后启动引擎。使用[固定问答](../../common/datasets/workshop.json)发起首次请求。检查 KV Client 写入与逐层保存指标，并核对本轮 FAKE 文件。
3. 保留 FAKE 文件，重启引擎后重放同一请求。检查外部命中、KV Client 加载及逐层等待完成指标。
4. 两次最终回答均需匹配参考答案之一，读写无相关错误。回读必须观察到本轮新建文件的实际读取。公共条件见[场景](../../common/scenarios/cache_restart_readback.yaml)，本组额外检查见 [case.yaml](case.yaml) 的 acceptance。
5. 对照两阶段的 test-report.json、observations.json 和 io.json 检查结果。缺失必要证据记未完成，已取得的业务断言不通过记失败。
