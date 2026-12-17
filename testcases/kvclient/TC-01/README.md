# TC-01 · DeepSeek-V4.1-Flash 缓存写入与重启回读

vLLM-Ascend → UCM → KV Client → FAKE。缓存方式为非逐层（整 Block）。

## 如何运行和判定

1. 在 [套件清单](../suite.yaml) 选择本用例。按[运行说明](../../README.md)检查计划和固定镜像，使用同一个每日服务启动。当前默认停用，独立验收后再加入日常批次。
2. 核对本轮Wheel 及其源码版本，安装后启动引擎。使用[固定问答](../../common/datasets/workshop.json)发起首次请求。检查 UCM 整块保存回调和写入字节增量。
3. 保留 FAKE 文件，重启引擎后重放同一请求。检查整块回读回调、外部命中 token 和加载字节增量。
4. 两次最终回答均需匹配参考答案之一，读写无相关错误。回读必须观察到本轮新建文件的实际读取。公共条件见[场景](../../common/scenarios/cache_restart_readback.yaml)，本组额外检查见 [case.yaml](case.yaml) 的 acceptance。
5. 对照两阶段的 test-report.json、observations.json 和 io.json 检查结果。缺失必要证据记未完成，已取得的业务断言不通过记失败。
