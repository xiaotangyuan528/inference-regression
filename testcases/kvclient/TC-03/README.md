# TC-03 · GLM-5.3-Flash 缓存写入与重启回读

vLLM-Ascend → Mooncake → KV Client → FAKE。缓存方式为逐层。

## 如何运行和判定

1. 保持[每日清单](../suite.yaml)不变。用 [A5 正式配置](../../../config/sites/a5-daily.json)或[独立联调配置](../../../docs/a5-assembly-trial.md)核对 `glm5_next_text`、45 层、隐藏维度 4096 和 W8A8_MXFP8 描述文件。
2. 核对插件与 Store 提交、Master 和 KV Client 插件加载。按[本组问答](data.json)发起请求。A5 从请求期间的 AscendStore 范围日志核对多个不同层的保存和 FAKE 新文件。每条提交成功记录必须匹配此前同一层、相同键数的成功保存记录，不能重复抵扣。
3. 保留 FAKE 文件，重启引擎后重放同一请求。检查外部命中增量、多层加载及返回字节数。短读和提交失败不能通过。
4. 两次最终回答均需匹配参考答案之一，读写无相关错误。回读必须观察到本轮新建文件的实际读取。公共条件见[场景](../../common/scenarios/cache_restart_readback.yaml)，本组额外检查见 [case.yaml](case.yaml) 的 acceptance。
5. 对照两阶段的 test-report.json、observations.json 和 io.json 检查结果。缺失必要证据记未完成，已取得的业务断言不通过记失败。
