# KV Client Wheel 从 FAKE 扩展到真实 ASU 的方案

2026-12-22 · 决策已确认 · 双后端实施暂缓 · [每日看护总览](daily-harness-design.md)

> 2026-12-28 补充。本文记录 HCCP KV-over-RoCE 的出包计划。若现场提供 NIDS 客户端或 HCOMM 服务，先查[真实盘框接口与验证步骤](kvclient-nids-storage.md)。这些路径可以独立评估，正式出包和站点计划保持不变。

## 1. 当前决定

**现阶段只用 UCM 官方 `develop` 出包，蓝区只验证 KV Client＋FAKE。** `feature_26A_kvclient` 仍在测试。等其中的 HCCP KV-over-RoCE 实现合入官方 `develop`，再从合入后的提交构建同时支持 FAKE 和真实 ASU 盘框的 Wheel。

| 阶段 | 出包侧 | 蓝区每日看护 | 绿区验证 |
|---|---|---|---|
| 现在 | 从 `develop` 取固定提交，交付含 FAKE 的 UCM＋KV Client Wheel | 通用套件默认 TC-02。[A5 正式清单](../config/sites/a5-daily.json)中 TC-01、02 使用 Wheel，TC-03、04 使用独立插件 | 可用同一包做 FAKE 联调，不能据此判定真实 ASU 通过 |
| 合入后首次试包 | 保留 FAKE，增加 HCCP 传输实现，每个目标组合产出一份 Wheel | 不安装盘框算子，复跑原有 FAKE 用例 | 下载蓝区已测 Wheel，另取黄区配套算子，使用真实盘框验证 |
| 双后端验收后 | 固化通过验证的构建参数和包清单 | 继续每天验证 FAKE | 按正式版本要求做端到端验证及 AISBench 评测 |

“同一份”限定在同一源码提交、构建目标、平台和 Python ABI 内。蓝区与绿区拿到的 **Wheel 文件 SHA-256 必须相同**。黄区提供的算子动态库单独管理，绿区不重新打包或替换 Wheel 内的库。不同平台和 ABI 是否能共用包需要单独验证。

在合入前，不把测试分支用作日常出包源，不拼接两个分支的代码或动态库，不因缺少 HCCP 阻塞当前 FAKE 出包。本文只记录设计，不修改上游、Fork 出包流程、站点配置或发布策略。

## 2. 为什么可以分两步做

| 对象 | 代码依据 | 对本方案的影响 |
|---|---|---|
| 官方 `develop` · [73d05e0](https://github.com/ModelEngine-Group/unified-cache-management/blob/73d05e0255a99caf8f117a09089b86b3b28ca07a/kv_semantics/src/trans_provider/trans_provider.cc#L16-L59) | [构建选项](https://github.com/ModelEngine-Group/unified-cache-management/blob/73d05e0255a99caf8f117a09089b86b3b28ca07a/kv_semantics/CMakeLists.txt#L42-L48)和传输工厂中有 FAKE、AICPU、AIV，缺少本次所需的 `HCCP_KV_OVER_ROCE` | 当前方案选择 FAKE。其他传输实现不代表这条盘框路径已经可用 |
| 官方 `feature_26A_kvclient` · [50a8e07](https://github.com/ModelEngine-Group/unified-cache-management/blob/50a8e0789757aa4e3146cd88e25c94555db2f494/kv_semantics/CMakeLists.txt#L39-L49) | FAKE 与 HCCP 各有开关。HCCP 默认关闭，[传输实现](https://github.com/ModelEngine-Group/unified-cache-management/blob/50a8e0789757aa4e3146cd88e25c94555db2f494/kv_semantics/src/trans_provider/hccp_kv_over_roce/hccp_kv_over_roce_trans_provider.cc#L336-L395)在运行时加载外部动态库 | 支持同包设计。正式参数以合入后的代码为准 |
| UCM 与 KV Client 的连接 | [UCM 根构建文件](https://github.com/ModelEngine-Group/unified-cache-management/blob/73d05e0255a99caf8f117a09089b86b3b28ca07a/CMakeLists.txt#L79-L83)通过 `BUILD_UCM_ASU` 纳入 `kv_semantics`。[当前 FAKE 模板](../tasks/daily/fake.yaml)已经使用 ASU Store | 蓝区仍要保留 ASU Store 和 KV Client。选择 `fake` 只决定实际存取走哪个后端 |

现有 [A5 TC-02 记录](tc02-a5-trial.md)中，rc13 脚本模式写入 4/4、重启回读 6/6，运行 ID 为 `c1bcca7f-82b0-4987-97f8-5b4ec9a0f878`。这是 FAKE 回归基线。双后端 Wheel、绿区真实盘框及对应 DSH 验收均需独立证据。

## 3. 何时启动双后端改造

以下条件满足后开始试包，分支名、PR 状态或时间点都不能代替源码检查。

1. 从官方 `develop` 选定包含目标变更的完整提交号。核对 CMake 开关、Provider 工厂注册、配置解析、动态加载和实际收发路径。若以压缩合并方式进入主线，按代码能力核对。
2. 确认构建环境能访问允许随源码提供的接口头文件和匹配的 CANN 开发依赖。蓝区没有盘框算子动态库也能完成构建、安装和 FAKE 运行。
3. 明确出包侧实际采用的构建入口、文件名、版本和清单格式。若同时改成 Nightly 版本规则，单独验证取包兼容性。

绿区准备可与试包并行。真实 ASU 验收前需要准备与该接口版本匹配的黄区算子、真实盘框、网络和站点参数。

## 4. 出包侧的最小改动

由 KV Client 出包流水线负责。沿用 UCM 已有的联编路径和独立的 KV Client 发布入口，保留 UCM 原有 PR、Nightly 和正式发布行为。每日看护只消费已发布的候选。

| 构建项 | 当前 FAKE 目标 | 合入后双后端目标 |
|---|---|---|
| UCM 接入 | `BUILD_UCM_ASU=ON` | 保持 |
| KV Client 运行平台 | `RUNTIME_ENVIRONMENT=ascend` | 按合入后的 CMake 检查支持范围 |
| FAKE | `BUILD_KV_CLIENT_PROVIDER_FAKE=ON` | 保持 |
| HCCP | 保持当前分支支持的参数集合，省略未实现开关 | 增加 `BUILD_KV_CLIENT_PROVIDER_HCCP_KV_OVER_ROCE=ON` |
| 编译依赖 | 当前可用的 Ascend 开发环境 | 加查 `KV_CLIENT_CANN_ROOT` 或可解析的 CANN 根目录、`acl/acl.h`、`libascendcl.so`、配套接口头文件 |
| 盘框算子 | 不打入 Wheel | 仍不打入 Wheel，只在绿区运行时加载 |

上表是**期望生效的 CMake 配置**。当前 [develop 的 Python 构建入口](https://github.com/ModelEngine-Group/unified-cache-management/blob/73d05e0255a99caf8f117a09089b86b3b28ca07a/setup.py#L160-L266)中，走 v1 时可由环境变量 `UCM_MAJOR_VERSION=1` 选择构建流程，`PLATFORM=ascend`、`BUILD_UCM_ASU=1` 传递平台和 ASU 选项。不要将 Python 的版本选择值直接写成 CMake 的 `-DUCM_MAJOR_VERSION=1`。合入后复查版本入口。

**重点检查参数有没有传到 KV Client。** [测试分支的 setup.py](https://github.com/ModelEngine-Group/unified-cache-management/blob/50a8e0789757aa4e3146cd88e25c94555db2f494/setup.py#L184-L214)未显式转发 HCCP 开关。先检查合入后的正式入口，优先使用受支持的传参方式。若仍无入口，在 KV Client 独立构建步骤中向同一次 CMake 配置传入选项。可评估预加载 CMake 缓存文件。若采用 [CMAKE_TOOLCHAIN_FILE 环境变量](https://cmake.org/cmake/help/latest/envvar/CMAKE_TOOLCHAIN_FILE.html)，要求 CMake 3.21 及以上、首次配置新的构建目录，且不能覆盖现有工具链。不要只导出同名环境变量后就判定双后端已启用。

离线配置试验仅覆盖测试分支的 CMake 生成阶段，使用占位 CANN 文件。单独设置同名环境变量时 HCCP 仍为关闭，显式传入 CMake 后能生成两种 Provider 的编译定义。未据此认定 ARM64 编译、Wheel 安装或真实 I/O 已通过。

每个构建目标只需把两种 Provider 编入同一套 KV Client 库。两种后端不要求分别编译两套 KV Client。检查[编译与链接规则](https://github.com/ModelEngine-Group/unified-cache-management/blob/50a8e0789757aa4e3146cd88e25c94555db2f494/kv_semantics/src/CMakeLists.txt#L125-L206)、`CMakeCache.txt`、实际编译命令及最终包内容，排除后续构建覆盖、重复打入旧库或误链接盘框算子。

## 5. 蓝区和绿区怎样消费同一份包

```text
官方 develop 固定提交 → KV Client 独立出包 → Wheel ＋ 清单
                                              │
                                蓝区校验并安装，运行 FAKE
                                              │ 记录版本和 Wheel SHA-256
                                              ▼
黄区配套算子库 ──只读挂载──→ 绿区校验并安装同一份 Wheel → 真实 ASU → 正式评测
```

### 5.1 明确三类信息

| 问题 | 建议记录位置 | 规则 |
|---|---|---|
| 这个包编进了什么 | 构建清单，建议新增 `providers` | 目前只声明 FAKE。确认两种实现编入后才可声明 `["FAKE", "HCCP_KV_OVER_ROCE"]` |
| 这轮选择了什么 | 站点配置和生效配置快照 | 蓝区显式选择 FAKE。绿区盘框用例显式选择 HCCP，校验实际初始化结果 |
| 实际验证通过了什么 | 每轮独立报告 | 用源码提交、Wheel 摘要、用例、运行 ID、实际后端和读写证据关联。绿区另记算子版本及摘要 |

当前 [文件名规则](../tasks/daily/artifact_specs.py)包含 `uc_manager_kvclient_fake`，[下载校验](../tasks/daily/download.py)要求 `backend="FAKE"`、匹配的 RC 版本、平台、文件名和来源。[历史候选恢复工具](../scripts/daily/candidate_release.py)也校验发行名。以上是当前消费端的约束。

- **兼容方案**。若现有包名与版本规则沿用，保留旧清单字段 `backend="FAKE"` 表示默认 FAKE 路径，另加能力列表。旧清单缺少能力字段时仅按 FAKE 使用。新版本必须更新清单摘要和 Wheel 摘要，不能复用旧摘要。
- **若出包侧已经换名或切换 Nightly 格式**，按实际约定同步文件名、版本解析、Release 标签、恢复工具、可信清单及测试。对新旧格式分别严格校验，不依赖名称猜测能力，不把 `backend` 改成拼接字符串。这项迁移可与双后端分开验收。

在看护仓库 `4a01688` 上用[下载测试](../tests/daily_wheel_download.py)的模拟 Wheel 做了 6 组离线检查。原清单和保留 `backend="FAKE"` 后新增 `providers` 的清单均能取包，新增字段原样保留。将 `backend` 改成 `FAKE,ASU` 或 `HCCP_KV_OVER_ROCE`、直接修改 Wheel 文件名、复用旧清单摘要均被拒绝。**下载器只保留附加字段，不验证新能力是否真实存在**，后续仍要补构建检查和绿区实测。

### 5.2 蓝区保持现有业务验收

使用[每日清单](../testcases/kvclient/suite.yaml)和[现有 Workflow](../workflows/daily-wheel.json)。[定时服务](../deploy/daily/kvclient-daily.service)和[手动试跑](../deploy/daily/manual-tc02.sh)均经 `nightly.py` 调起 Docker。离线预览确认脚本与 DSH 均选择 TC-02＋FAKE。保持 TC-02 的 vLLM-Ascend、UCM Connector、MiniMax-M2.7 W8A8-QuaRot、八卡逐层模式。安装后执行写入、保留本轮缓存、重启引擎、回读同一前缀。

- 写入阶段保留四项判定。无缓存错误，KV Client 写入且有本轮新增对象，逐层写入生效，回答符合规则。
- 回读阶段保留六项判定。无缓存错误，外部命中，KV Client 加载，逐层等待完成，读到本轮对象，回答符合规则。

继续使用 [FAKE 配置校验](../tasks/daily/fake_store.py)和[文件与指标证据](../tasks/daily/cache_evidence.py)。只要取包接口兼容，双后端不要求更改蓝区用例、手动与定时入口、Docker 启动方式、Script 顺序执行或 DSH 逐步决策逻辑。阶段验收仍按有效站点策略和[现有放行范围](../config/release.yaml)执行。

### 5.3 绿区新增真实盘框配置和证据

绿区按已经通过蓝区看护的版本和摘要下载 Wheel，从黄区获取配套 `libhccp_kv_over_roce.so` 及其依赖。验证来源和摘要后只读挂载到容器。接口与算子应配套管理，盘框地址、端口和凭据留在站点。

按[测试分支配置说明](https://github.com/ModelEngine-Group/unified-cache-management/blob/50a8e0789757aa4e3146cd88e25c94555db2f494/kv_semantics/docs/guide/hccp-kv-over-roce-provider.md#L39-L95)选择一种方式，以下只列关键字段，实际值在合入后复核。

| 入口 | 传输选择与动态库 | 绿区站点另行提供 |
|---|---|---|
| UCM 内联配置 | `asu_trans_provider_backend: hccp_kv_over_roce`、`asu_hccp_kv_roce_lib_path` | 与设备和盘框对应的 `asu_ids`、`asu_ips`、`asu_ports` 等 |
| UCM 通过 `asu_config_path` 加载 KV Client 配置 | `transport.provider_type=HCCP_KV_OVER_ROCE`、`transport.hccp_kv_roce_lib_path` | 视图、设备、`transport.asu_ids`、各 `asu_info.<id>` 等 |

指定 `asu_config_path` 时以外部文件为准。显式填写**容器内**动态库绝对路径。当前测试分支还支持环境变量及默认库名，正式验收应记录实际加载的文件，避免意外加载其他版本。

若绿区复用本框架，需在[用例计划](../tasks/daily/plans.py)和存储配置处增加后端选择，单独实现真实 ASU 证据采集。复用请求、重启、回答判定和报告归档。真实后端的读写成功要有盘框或传输层证据，保留蓝区的 FAKE 文件检查。不能只删除现有 `FAKE` 限制。

## 6. 合入后的验收与回退清单

| 顺序 | 要做的事 | 通过条件 |
|---|---|---|
| 1 | 核实官方源码和编译参数 | 确认两个 Provider 可创建。按测试分支示例核查 `UCM_ASU_ENABLE_FAKE_PROVIDER=1` 和 `UCM_ASU_ENABLE_HCCP_KV_OVER_ROCE_PROVIDER=1`，留存源码提交、配置和编译记录 |
| 2 | 检查 ARM64 Wheel | 核对包内 ASU Store、KV Client、传输库和依赖。包内无盘框算子，使用 `readelf -d` 核查无对该库的启动期强依赖 |
| 3 | 蓝区无算子回归 | 无盘框动态库时安装、启动和 TC-02 成功，八卡逐层写入 4/4、回读 6/6。其他已启用用例按各自标准通过 |
| 4 | 绿区核对同包和动态加载 | Wheel 摘要与蓝区一致，实际加载指定库，初始化、建连和内存注册成功。记录算子版本、摘要及接口兼容性 |
| 5 | 真实盘框读写 | 有本轮盘框写入成功证据。重启后外部命中、加载及等待完成，读取能关联本轮写入，回答正确，无相关错误或 FAKE 回退 |
| 6 | 做失败对照 | 明确选择 HCCP 后，对缺库、接口不匹配、缺少实际收发能力、盘框不可达分别验证。报告指出失败阶段且不得通过。切回 FAKE 后无算子仍能独立运行 |
| 7 | 正式放行 | 按绿区既定数据集与阈值执行 AISBench，核对端到端报告和版本。只有 FAKE 证据时不能签署真实 ASU 通过 |

测试分支在加载时检查 `Init`、`CreateConnection`、`DeleteConnections`、`RegisterMemory` 等符号。若提供 `GetAbiVersion`，需核对返回值。加载成功仍须验证 [Send 的真实调用](https://github.com/ModelEngine-Group/unified-cache-management/blob/50a8e0789757aa4e3146cd88e25c94555db2f494/kv_semantics/src/trans_provider/hccp_kv_over_roce/hccp_kv_over_roce_trans_provider.cc#L995-L1015)。缺少业务证据时结论为未完成。对于已经执行且断言不通过的用例，记录业务失败。

**回退**。双后端试包异常时停止其晋级，保留失败证据。蓝区可从已确认的构建配置重新生产 FAKE 候选并按来源重新校验。绿区修复环境或重新选择已验证的配套版本后复测。禁止用旧包冒充本次候选、静默退回 FAKE 或在原版本下替换包文件。

## 7. 增量工作量判断

| 范围 | 预计改动 | 前提和主要工作 |
|---|---|---|
| KV Client 出包 | 小至中 | 合入后能复用上游实现。传参通畅时增加一个 HCCP 开关和相应的构建、产物检查。若入口不透传，需补参数传递 |
| 蓝区每日看护 | 小 | 保留既有取包接口和 FAKE 默认值时，可沿用现有用例与执行链。改发行名或版本格式会增加兼容测试 |
| 绿区部署与验收 | 中，工作量最集中 | 准备配套算子、盘框环境、容器挂载、真实读写证据和异常验证。若需要跨设备适配或新指标，按实测再评估 |
| 通用编排 | 预计无改动 | 继续让 Script、DSH 按同一 Workflow 执行。后端差异留在构建、环境、配置和验收适配处 |

**恢复实施时先做的事**。在合入后的官方 `develop` 重新核对构建开关和传参入口，产出一份能在无算子的蓝区通过 TC-02 的候选，再以同一摘要交给绿区验证。届时更新本页的源码基线、实测包摘要、环境、运行 ID 和结论。
