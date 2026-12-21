# TC-02 在 A5 上的手动联调记录

2026-12-21 · [总体设计](daily-harness-design.md) · [用例与断言](../testcases/kvclient/TC-02/README.md) · [A5 环境配置](../environments/a5.yaml)

**截至本次记录，现场停在宿主机预检。确认 1 个代码缺陷，即设备表解析不兼容。** 其余现象涉及证书信任、下载提示、共享入口和显存预算。还没有本轮缓存读写的业务结论。

## 现场问题与处理

| 现象 | 是否属于 Bug | 原因与处理 | 复核结果 |
|---|---|---|---|
| 第一次下载脚本报 `curl (60)`，证书链中有自签名证书 | 否，站点信任链问题 | 现场未能用当前信任库建立 TLS 信任。仅对本轮公开下载设置临时例外，单独核对脚本 SHA-256、固定源码提交、工具包及候选清单摘要。正式部署应补齐可信 CA | 已看到脚本和工具包摘要校验成功。尚未确认站点证书链已修复 |
| 看到 `FETCH_HEAD` 后一段时间没有新输出 | 可用性问题 | 原命令静默下载约 237 MB 的工具包。新入口增加下载前提示，支持指定已下载的 `TC02_TOOLS_ARCHIVE`，复用前重新校验 | 现场确认复用旧文件成功。包名含 A2，只复用其中的 ARM64 工具，基础镜像仍为 A5 |
| 八张健康卡全部报“健康异常或 HBM 信息缺失” | **是，环境层解析缺陷** | 旧解析器要求卡号与型号同列，进程行带 Chip。现场 950PR 分列且不带 Chip。统一修复[设备观测](../scripts/daily/ascend_devices.py)，保留 A2 格式 | 用现场表格回放可识别 8 张卡及 6 号卡已有进程。第二次现场输出已正确显示每卡剩余显存 |
| 独占策略不允许卡上有进程，最初的手动入口也无法指定共享 | 独占拦截符合设计，手动入口缺少共享选项 | 经现场确认允许共用后，用 `TC02_SHARED=1` 将本轮共享选择传给首次检查、计划预览和实际执行。保留原进程，不改正式站点 | 已用模拟进程表覆盖共享、独占、信息缺失和退出清理。资源检查仍然生效 |
| 共享后要求每卡 111,412 MB，现场只剩 76,658 至 76,957 MB | 否，预算超出当时的空闲量 | 原比例 0.85 按整卡容量计算。增加临时参数 `TC02_GPU_MEMORY_UTILIZATION=0.50`，同时改变预检、首次启动和回读重启的参数 | 按现场快照回放，0.85 拦截，0.50 通过预检。已验证计划传入 `--gpu-memory-utilization 0.5`，现场启动结果待补 |

## 两次显存快照

两次采样时刻不同。卡上其他任务的显存用量可能变化，不能根据第一次的进程表推断第二次占用来源。

| 采样 | 现场观察 | 可以得出的结论 |
|---|---|---|
| 第一次，原始 `npu-smi 25.6.0` | 8 张 Ascend950PR，单卡总量 131,072 MB，健康均为 OK。6 号卡已用 5,580 MB，剩余 125,492 MB，有一个进程显示使用 306 MB | 旧解析器误报。修复后同一快照满足 85% 的显存要求，按独占策略仍会拦截 6 号卡 |
| 第二次，修复后的预检 | 0 至 7 号卡分别剩余 76,937、76,956、76,953、76,957、76,937、76,955、76,658、76,940 MB | 原预算对每张卡均过高。按 50% 预算，最紧张的卡仍有 11,122 MB 的理论差额 |

预检最低要求取配置下限与整卡容量乘以显存比例向上取整后的较大值。本次 A5 下限为 50,000 MB。按 85% 计算为 111,412 MB，按 50% 计算为 65,536 MB。差额只对采样时刻有效。框架没有预占这部分显存，权重、通信缓冲区、激活及 KV Cache 的实际用量还要看引擎日志。

## 测试范围与复现

- 基础镜像 `quay.io/ascend/vllm-ascend:v0.30.0-a5`，现场为 ARM64、Python 3.12.16。只确认 Python 能发现 torch_npu、vllm 和 vllm_ascend 模块，算子及模型兼容性仍需实跑。
- 模型为 MiniMax-M2.7 W8A8-QuaRot，TP8，UCM Connector 经 KV Client 访问 FAKE。沿用 TC-02 的逐层写入、引擎重启、外部命中、逐层加载与回答校验。
- [手动入口 97ed8f3](https://github.com/xiaotangyuan528/inference-regression/blob/97ed8f3eeac0065cb8bf197375cc901d95372c93/deploy/daily/manual-tc02.sh)固定[运行代码 89c5db8](https://github.com/xiaotangyuan528/inference-regression/tree/89c5db833b031298bc9ccc2fc7c6110e9d76a333)和候选 `0.1.0rc10`。手动调用 `nightly.py`，依次进入 Docker 宿主机入口、容器内 `run-daily.sh` 和任务分发器。本轮为 `script`，不使用 DSH 网关，不发通知、不启用定时、不发布。
- 在已取得上述脚本的仓库根目录，可按下方命令显式选择共享和预算。默认验证下载证书。指定 `TC02_TOOLS_ARCHIVE` 时使用现场已有工具包。没有共用授权时，去掉两个临时变量，恢复独占与环境默认预算。

```bash
TC02_SHARED=1 TC02_GPU_MEMORY_UTILIZATION=0.50 bash deploy/daily/manual-tc02.sh a5
```

[设备与共享策略回归](../tests/test_shared_tc02.py)覆盖现场格式、两次空闲量、异常卡和预算边界。工作站用真实候选包和模拟设备、模拟 Docker 演练至容器调用处。现场仍需记录本轮 `BATCH_REPORT`、`RUN_ID`、镜像完整 ID、两阶段引擎日志和用例报告。缺少上述运行证据时保持 **未完成**，不能计作业务失败、DSH 验收或 RC 放行。

## 变更与回归定位

| 变更 | 对应文件与证据 |
|---|---|
| [950PR 表格修复](https://github.com/xiaotangyuan528/inference-regression/commit/c2dcf7dd308e64bb2057278bd9d53b0a802ed335) | 设备解析和临时预检兼容两种卡表。独占时仍须空闲，缺失进程表或异常健康状态仍阻断 |
| [共享试跑](https://github.com/xiaotangyuan528/inference-regression/commit/35acd28c1a290a6a29390247bafaa8d2f691a563) | 显式选择后在首次检查、计划和实际运行应用同一共享策略 |
| [显存预算](https://github.com/xiaotangyuan528/inference-regression/commit/89c5db833b031298bc9ccc2fc7c6110e9d76a333)与[手动入口](https://github.com/xiaotangyuan528/inference-regression/commit/97ed8f3eeac0065cb8bf197375cc901d95372c93) | 共享时可以指定比例。比例无效或单卡预算不足即停止，[分支回归汇总](daily-decoupling-review.md#共享显存调整后的回归)记录离线验证范围 |
