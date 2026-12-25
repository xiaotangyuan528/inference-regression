# TC-05 · GLM-5.3 缓存写入与重启回读

SGLang → UCM → KV Client → FAKE。缓存方式为集中写入、逐层加载。

本组默认停用。对照 [GLM 模型配置](https://huggingface.co/zai-org/GLM-5.3/raw/main/config.json)，检查 `glm_moe_dsa`、78 层和隐藏维度 6144。镜像需支持 SGLang Direct Linker 的批量卸载和逐层加载。仅有批量 HiCache 命中记录不足以验收。

## 如何运行和判定

1. 保持[每日清单](../suite.yaml)不变。按 [A5 独立试跑](../../../docs/a5-trials.md)核对 ModelSlim W8A8 权重与 `images.sglang-ucm` 镜像。单独试跑以 GitHub HTTPS 响应时间折算北京时间，选择当天 A5 Nightly。TP8 为单机试验参数。
2. 核对 Wheel 及其源码版本，安装后启动引擎。使用[固定问答](../../common/datasets/workshop.json)发起首次请求。确认 Direct Linker 批量卸载完成，并检查 FAKE 新文件。
3. 保留 FAKE 文件，重启引擎后重放同一请求。核对两份启动配置都指向本轮 FAKE。按 8 个 TP rank 逐一检查 78 层加载完成，缺层、缺 rank 或提交和等待发生异常均不能通过，后续重试成功也保留前面的错误。
4. 两次最终回答均需匹配参考答案之一，读写无相关错误。回读必须观察到本轮新建文件的实际读取。公共条件见[场景](../../common/scenarios/cache_restart_readback.yaml)，本组额外检查见 [case.yaml](case.yaml) 的 acceptance。
5. 对照两阶段的 test-report.json、observations.json 和 io.json 检查结果。缺失必要证据记未完成，已取得的业务断言不通过记失败。

在站点运行 `python3 daily.py report --verify` 核对本次归档。与另一组一起预检可使用 `python3 daily.py replay 0.1.0rc16 --group kvclient/ucm-next --check`。每组独立通过后再改每日清单。
