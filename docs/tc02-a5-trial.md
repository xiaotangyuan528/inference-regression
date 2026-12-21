# TC-02 在 A5 上的手动联调记录

2026-12-21 · [总体设计](daily-harness-design.md) · [用例与断言](../testcases/kvclient/TC-02/README.md) · [A5 环境配置](../environments/a5.yaml)

**A5 已用独立诊断包跑通 TC-02。** 运行 ID `91dd0b38-260d-4bd6-8d8e-306770fae5b4`，环境为 950PR、TP8、MiniMax-M2.7 W8A8、UCM Connector 与 KV Client FAKE。编排模式 script，使用共享设备，取包、安装、启动、写入、重启、回读均成功，批次退出 0，通知关闭。该结论仅覆盖本次手动功能验证。

## 2026-12-21 第七次联调与标准候选复验

[第二版手动包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a5-hostmap-20261221.2) 使用框架 `db186db` 和 KV Client 诊断源码 `c40cdcf`，Wheel 版本 `0.0.0rc121`。从运行输出可核对两次启动分别为 200.523 秒和 191.558 秒，写入 22.177 秒，回读 19.492 秒。通过时仍要求外部缓存命中、KV Client 读取、逐层等待成功、实际读到本轮对象、回答正确和无相关错误。第六次的 97% 属于上轮观测，未作为本次判定值。

| 问题 | 归属及依据 | 处理 |
|---|---|---|
| 950PR 全部报告设备信息缺失 | 环境层未识别卡表格式 | 增加分列卡号及进程解析，保留设备健康检查 |
| 共享时预算超过剩余显存 | 资源配置 | 在已分配范围内按最小可用 HBM 预留余量 |
| W8A8 融合算子与 sigmoid 编译报错 | 推理引擎和算子版本组合 | 独立镜像层和 A5 启动配置，见下文联调记录 |
| AsuStore 拒绝整数列表 | 框架 FAKE 模板字段类型 | 使用字符串命名空间并在启动前校验 |
| 发送缓冲区注册返回 107000 | 当前 CANN 上锁页内存被重复请求锁页注册 | 单设备对照及修复包八卡联调通过，另测原始源码的普通注册路径 |
| FAKE 回读事件队列溢出 | 框架证据采集重复计数 | 每个对象只采集首次访问，保留全部回读断言，第七次联调通过 |

[上游默认发送缓冲区](https://github.com/ModelEngine-Group/unified-cache-management/blob/d157c5d69c4cba95bdff561d53615cc3b2e6a6b5/kv_semantics/include/kv_types.h#L226-L230) 使用 128 个 4160 字节的槽位。单槽大小已按 64 字节对齐，合计 532480 字节，与 [传输任务初始化](https://github.com/ModelEngine-Group/unified-cache-management/blob/d157c5d69c4cba95bdff561d53615cc3b2e6a6b5/kv_semantics/src/trans/task/trans_task_executor.cc#L63-L79) 和现场错误大小一致。该分配与模型名称无关。

[KV Client 独立脚本](https://github.com/ModelEngine-Group/unified-cache-management/blob/d157c5d69c4cba95bdff561d53615cc3b2e6a6b5/kv_semantics/kv_test/build.sh) 从子工程配置，未指定 `ASCEND_SUPPORTS_REGISTER_PIN`。干净构建且无额外选项时，宏未定义，进入 [aclrtHostRegister 分支](https://github.com/ModelEngine-Group/unified-cache-management/blob/d157c5d69c4cba95bdff561d53615cc3b2e6a6b5/kv_semantics/src/common/runtime/ascend/ascend_buffer.cc#L74-L90)。[UCM 根构建](https://github.com/ModelEngine-Group/unified-cache-management/blob/d157c5d69c4cba95bdff561d53615cc3b2e6a6b5/CMakeLists.txt#L21) 默认打开开关。rc10 和 rc11 的动态库均使用 V2。已有构建目录可能保留旧缓存值，最终以实际装载的动态库为准。

A5 原始源码复验采用 [rc13 独立编译脚本](https://github.com/xiaotangyuan528/unified-cache-management/blob/4d870f9d3267bd1260a99ab1df6ca9dc10ec408a/.github/kvclient/build_ascend.py)。沿用 rc11 官方源码 `9ab97778`，对照团队的 `kv_test/build.sh`，只在独立的 `kv_semantics` 构建目录显式设置 `ASCEND_SUPPORTS_REGISTER_PIN=OFF`。只读校验已发布的 rc11 包，以其 UCM 内容为基础，将三份独立编译的动态库与包元数据写入新 Wheel。核对 `libkv_transport.so` 使用普通映射接口，并检查原 UCM 文件的字节内容。全局修改选项会影响同次根构建的 UCM 传输目标，rc12 方案已停用。rc13 需单独执行 TC-02 并留存报告，不能沿用第七次联调结论。

## 2026-12-21 第六次联调

- Ascend 950PR 单卡探针对相同的 532480 字节锁页缓冲区做了对照。原注册参数 `0x10000002` 返回 107000。仅传 `0x2` 时，注册、获取映射指针、注销和释放均返回 0。见 [KV Client 修改](https://github.com/xiaotangyuan528/unified-cache-management/commit/c40cdcfcc528cf5b9d751676171c3e21102a5b9e) 和 [ARM64 构建记录](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50817535790)。原 rc10 和 rc11 均未包含该修复。
- `3f6bf20e-f39e-4bd2-b28a-0b6a887d89d6` 使用修复版 `0.0.0rc121`、框架 `d9dd7d1`，共享 TP8，脚本编排。读请求 HTTP 200，引擎打印外部前缀命中率 97%。`readback.log` 报 `FAKE read event queue overflow`。第 1120 行请求结束，第 1121 至 1122 行进入停服，第 1151 行才出现 EngineDeadError。首次失败来自采集器。不能由命中率推定回答正确或逐层加载成功。
- 新采集器只记录每个本轮对象首次被读，继续要求实际读取、外部命中、KV Client 加载、逐层等待完成、答案正确和无读写错误。若采集异常，保留模型回复并按未完成退出。在 Linux 上对 144 个文件交替读取 36864 次，队列上限 16384。原实现溢出，修复版识别全部 144 个文件。未修改宿主机内核参数。
- [第二版手动对照包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a5-hostmap-20261221.2) 沿用相同修复 Wheel。核对下载摘要后在原主机执行 `python3 tc02-a5.pyz /上一轮的/daily.XXXX`。读取上轮镜像和八卡分配，创建新批次和独立 FAKE 缓存，关闭通知与发布。检查 `output/readback/test-report.json`、`observations.json`、`io.json` 和最终批次结论。

## 2026-12-21 第五次联调

`9a581b79-c1b3-4712-b512-06cd3a6a04bf` 确认 `kv_ns_ids: '100'`、FAKE、逐层配置。传输初始化报主机内存错误。更早的 `ascend_buffer.cc:205` 指向主机内存映射，[CANN 107000 表示入参校验失败](https://www.hiascend.com/doc_center/source/en/CANNCommunityEdition/910/API/runtimeapi/aclcppdevg_03_1345.html)。`aclrtMallocHost` 已成功，后续调用涉及注册及获取映射指针。KV 缓存可用 76.39 GiB 与该错误分开记录。

[rc10 分配路径](https://github.com/ModelEngine-Group/unified-cache-management/blob/b186cf59affa2c137d5c932995b20eced439627b/kv_semantics/src/common/runtime/ascend/ascend_buffer.cc#L188-L215) 将锁页内存送入[通用注册函数](https://github.com/ModelEngine-Group/unified-cache-management/blob/b186cf59affa2c137d5c932995b20eced439627b/kv_semantics/src/common/runtime/ascend/ascend_buffer.cc#L72-L93)。依据 [CANN Host 内存管理](https://www.hiascend.com/document/detail/zh/CANNCommunityEdition/930beta2/API/runtimeapi/docs/zh/api_ref/11-02_host_memory_management.md)，PINNED 用于非锁页内存。实际镜像为 9.2.1，单卡探针对照结果见第六次记录。

在仍有原设备使用权的宿主机执行 `python3 scripts/daily/host_register_probe.py /绝对路径/daily.XXXX`。探针复用归档的完整镜像 ID，临时容器仅映射分配列表首卡，关闭网络，不挂模型，不重置设备。对比 MAPPED + PINNED 与 MAPPED 两组参数。两次申请均为 532480 字节加 4095 字节对齐余量。若前者返回 107000 且后者注册、取指针和回收均成功，可向 KV Client 提交按内存来源区分注册标志的修复。不能全局去掉普通内存需要的标志。探针不计作每日用例。

## 2026-12-21 第四次联调

脚本批次 `6e8c1aca-edb8-42b5-83d0-12cbb337ecb3` 已加载 54/54 个分片，报告可用 KV 缓存 76.39 GiB。首条具体异常在 `output/write-engine.log` 第 711 行。UCM 注册 KV 缓存时，AsuStore 拒绝了旧模板的整数列表 `kv_ns_ids: [100]`，返回 -50000。尚未发送推理请求。

[rc10](https://github.com/ModelEngine-Group/unified-cache-management/blob/b186cf59affa2c137d5c932995b20eced439627b/ucm/store/asu/cc/asu_store.cc#L184-L213) 和 [rc11](https://github.com/ModelEngine-Group/unified-cache-management/blob/9ab97778d52d349bc8d257a4ab346fe7ebd91959/ucm/store/asu/cc/asu_store.cc#L184-L213) 接受非空命名空间字符串或字符串映射。FAKE 模板固定为 `kv_ns_ids: "100"`，保留数字列表 `asu_ids: [1]`。命名空间在一次写入和重启回读间保持不变，通过每轮独立的 FAKE 数据目录隔离运行。两阶段均在启动前校验。共享和脚本试跑不作为正式放行证据。

## 2026-12-21 第三次联调

脚本批次 `71382605-5b8a-42e6-9cb5-e872ead86739` 的 `write-engine-argv.json` 已确认 TP8、关闭 GMM 融合且未启用专家并行。启动 186.554 秒后失败。日志第 572 行及下游编译栈指向 `swiglu_quant.py` 的 `tl.sigmoid(x1)`，内部指数运算不接受 BF16。引擎在显存探测用的模拟前向过程中触发此错误，未执行缓存测试。

A5 构建镜像时按 [vLLM-Ascend #19519](https://github.com/vllm-project/vllm-ascend/commit/06aac4532fc338f4db85c4cc71a0d84074de5f15) 将 sigmoid 的输入临时转换为 FP32。保留 W8A8 权重、全局数据类型与输出类型。在独立 Docker 层核验 v0.30.0 原文件与修复结果的 SHA-256，已修复时无需重复改动，未知文件拒绝修改。原基础镜像和已固定的成品镜像不变。后续 A5 联调已越过该编译阶段。

## 2026-12-21 第二次联调

A5 批次 `feea54f9-5195-4bcc-9e2b-4e8be8835867` 使用脚本模式、TP8、W8A8 和 rc10。下载、安装通过，首次启动 182.513 秒后退出。现场 `output/write-engine.log` 第 658 行记录 `aclnnDequantSwigluQuantV2` 的 `EZ0026`，clamp_limit 收到 0。未进入业务请求。

[vLLM-Ascend v0.30.0 的 W8A8 路径](https://github.com/vllm-project/vllm-ascend/blob/v0.30.0/vllm_ascend/quantization/methods/w8a8/w8a8_dynamic.py#L441-L476)表明第 474 行位于 MC2 分支。对照测试只在 A5 的 MiniMax W8A8 环境配置中关闭专家并行，保留 TP8 和关闭 GMM 融合的设置。该版本在[未启用专家并行时选择 ALLGATHER](https://github.com/vllm-project/vllm-ascend/blob/v0.30.0/vllm_ascend/ascend_forward_context.py#L397-L399)。不改权重或算子参数。A2 和 A3 的专家并行保持开启。第七次已通过两次推理和缓存检查，试跑不验证 EP 性能。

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

## 现场首次启动失败

脚本批次 `batch.qkd3nxp5` 的运行 ID 为 `d7bf8576-c7d8-4150-8b82-72969542c128`。看 `output/write-engine.log` 的第 528–554 行，八个 Worker 各报告 27.0835 GB 的权重加载量。第 658 行首次报 `aclnnGroupedMatmulSwigluQuantWeightNZ` 的配置缺失，错误码 `EZ1013`。本轮 50% 预算通过了预检，日志没有显示本次因显存不足退出。

| 核对项 | 结果 |
|---|---|
| 实际环境 | Ascend950PR，vLLM 和 vLLM-Ascend 0.30.0，torch-npu 2.10.0.post7，CANN 9.2.1。现场 ascend950 目录列出 V2 算子。 |
| 故障定位 | [W8A8 动态量化实现](https://github.com/vllm-project/vllm-ascend/blob/v0.30.0/vllm_ascend/quantization/methods/w8a8/w8a8_dynamic.py#L407-L485) 在融合路径直接调 WeightNZ。运行时没有找到其 JSON 配置。当前属于引擎与算子兼容问题，尚不能据此判定 KV Client 功能失败。 |
| 本轮调整 | 仅 [A5 的 W8A8 参数](../environments/profiles/a5/profile.minimax-w8a8-tp8.yaml) 关闭 `fusion_ops_gmmswigluquant`，使用引擎已有的拆分计算路径。保留原权重、TP8、专家并行、逐层缓存和同一候选包。不改镜像内源码，不重命名算子文件。 |
| 复测证据 | 在 `plan.json` 核对 `engineOptions`。在写入与回读两次启动的 `*-argv.json` 中核对 `--additional-config` 和显存比例。须继续核对模型答案、逐层写入、外部命中和加载完成。 |

## 换到 A3 是否复现

同一个客户端和模型可以复用。引擎镜像及其编译出的算子需要匹配硬件。以下结论针对 vLLM-Ascend 0.30.0 的源码，未在 A3 实跑。

| 环境 | 能从上游确认的内容 | 本仓库的处理 |
|---|---|---|
| A3，910_93 | [A3 编译清单](https://github.com/vllm-project/vllm-ascend/blob/v0.30.0/csrc/build_aclnn.sh#L142-L194)包含 `grouped_matmul_swiglu_quant`，[算子注册](https://github.com/vllm-project/vllm-ascend/blob/v0.30.0/csrc/gmm/grouped_matmul_swiglu_quant/op_host/grouped_matmul_swiglu_quant_def.cpp#L67-L68)包含 `ascend910_93`。[CANN 支持表](https://www.hiascend.com/document/detail/en/CANNCommunityEdition/910/API/aolapi/context/ops-transformer/aclnnGroupedMatmulSwigluQuantWeightNZ.md)列有 A3。 | 选 A3 配套镜像，按默认融合路径预热并完成一次实际请求，再执行整条 TC-02。若镜像缺少算子或搜索路径失效，仍可能报同样的错。 |
| A5，950PR | [A5 编译清单](https://github.com/vllm-project/vllm-ascend/blob/v0.30.0/csrc/build_aclnn.sh#L195-L232)未包含这一自定义算子。CANN 目录中的 V2 与当前 W8A8 分支请求的 WeightNZ 不能仅凭名称近似就当成同一实现。 | 在该权重的环境配置中关闭这一项融合，保留其他启动参数。验证时分别记录服务就绪、推理、缓存写入与重启回读。 |

在目标机替换镜像时，记录镜像 ID、驱动、CANN 和 vLLM-Ascend 版本，检查算子目录与模型预热结果。只发现文件不能证明算子可执行。无需从 A5 复制 JSON 或动态库到 A3。

## 测试范围与复现

- 基础镜像 `quay.io/ascend/vllm-ascend:v0.30.0-a5`，现场为 ARM64、Python 3.12.16。已确认模块版本和权重加载，拆分算子兼容性仍需实跑。
- 模型为 MiniMax-M2.7 W8A8-QuaRot，TP8，UCM Connector 经 KV Client 访问 FAKE。沿用 TC-02 的逐层写入、引擎重启、外部命中、逐层加载与回答校验。
- [当前手动入口](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261221.3/manual-tc02.sh)固定运行代码与候选 `0.1.0rc11`。早期 A5 现场记录使用 rc10，第六和第七次使用独立诊断包。离线 DSH 自检只检查镜像工具。实际批次从 `DAILY_MODE=script` 起算，关闭通知、定时和发布。`TC02_TOOLS_ARCHIVE` 可指定已有工具包，仍会核对摘要。
- A5 默认共享。程序只检查已分配的卡，按最小空闲值减去预留量，再向下取整到 GiB，最后以配置的比例为上限。现场 76,658 MiB 的样本可用 66 GiB，换算为 0.515625。启动前仍要求每张卡至少空闲 75,776 MiB。快照在本轮 `hbm.json`，其他进程仍可能改变实际可用量。
- 首次排查建议固定原比例对照，后续使用自动预算。以下命令任选一条，不并行运行。

```bash
# 只改融合开关，复用上轮 50% 预算
TC02_GPU_MEMORY_UTILIZATION=0.50 bash deploy/daily/manual-tc02.sh a5
# 共享，自动预算，默认预留 8 GiB
bash deploy/daily/manual-tc02.sh a5
# 仅调整每卡预留，不能与固定比例一起指定
TC02_HBM_RESERVE_GIB=12 bash deploy/daily/manual-tc02.sh a5
# 显式独占，恢复环境显存预算，要求八卡空闲
TC02_SHARED=0 bash deploy/daily/manual-tc02.sh a5
```

[设备与共享策略回归](../tests/test_shared_tc02.py)覆盖现场格式、两次空闲量、异常卡和预算边界。工作站用真实候选包和模拟设备、模拟 Docker 演练至容器调用处。现场仍需记录本轮 `BATCH_REPORT`、`RUN_ID`、镜像完整 ID、两阶段引擎日志和用例报告。缺少上述运行证据时保持 **未完成**，不能计作业务失败、DSH 验收或 RC 放行。

## 变更与回归定位

本次[手动入口 3b10055](https://github.com/xiaotangyuan528/inference-regression/blob/3b10055a62fcf4426fdb0a4660913ff9f0250737/deploy/daily/manual-tc02.sh)固定[运行代码 1e00bdb](https://github.com/xiaotangyuan528/inference-regression/commit/1e00bdba71c67a5678a7c3962f87a1bdd9e2f973)。已核对 GitHub 下载摘要、A5 预算和 A2 参数隔离。下面保留早期处理记录。

| 变更 | 对应文件与证据 |
|---|---|
| [950PR 表格修复](https://github.com/xiaotangyuan528/inference-regression/commit/c2dcf7dd308e64bb2057278bd9d53b0a802ed335) | 设备解析和临时预检兼容两种卡表。独占时仍须空闲，缺失进程表或异常健康状态仍阻断 |
| [共享试跑](https://github.com/xiaotangyuan528/inference-regression/commit/35acd28c1a290a6a29390247bafaa8d2f691a563) | 显式选择后在首次检查、计划和实际运行应用同一共享策略 |
| [显存预算](https://github.com/xiaotangyuan528/inference-regression/commit/89c5db833b031298bc9ccc2fc7c6110e9d76a333)与[手动入口](https://github.com/xiaotangyuan528/inference-regression/commit/97ed8f3eeac0065cb8bf197375cc901d95372c93) | 共享时可以指定比例。比例无效或单卡预算不足即停止，[分支回归汇总](daily-decoupling-review.md#共享显存调整后的回归)记录离线验证范围 |
