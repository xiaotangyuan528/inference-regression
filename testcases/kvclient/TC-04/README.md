# TC-04 · DeepSeek-V4.1-Flash 缓存写入与重启回读

SGLang → Mooncake → KV Client → FAKE。缓存方式为非逐层（整 Block）。

## 如何运行和判定

1. 保持[每日清单](../suite.yaml)不变。按 [A5 独立试跑](../../../docs/a5-trials.md)核对 DeepSeek-V4.1-Flash 的 FP8 权重、SGLang B051、Mooncake 插件与 Store 提交。
2. 核对 Master 和 KV Client 插件加载，使用[固定问答](../../common/datasets/workshop.json)发起首次请求。A5 使用 Direct Linker 的整 Block 预取模式，要求卸载成功、实际卸载计数增加并产生 FAKE 新文件。
3. 重启后发送相同请求，核对预取任务成功完成及本轮文件实际读取。其他环境采用 HiCache 时单独检查 `page_first` 布局与预取 token 增量。
4. 两次最终回答均需匹配参考答案之一，读写无相关错误。回读必须观察到本轮新建文件的实际读取。公共条件见[场景](../../common/scenarios/cache_restart_readback.yaml)，本组额外检查见 [case.yaml](case.yaml) 的 acceptance。
5. 对照两阶段的 test-report.json、observations.json 和 io.json 检查结果。缺失必要证据记未完成，已取得的业务断言不通过记失败。
