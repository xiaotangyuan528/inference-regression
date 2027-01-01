# 核心功能每日构建守护 Harness 方案与进展

更新于 2027-01-01 · [用例清单与接入规范](../testcases/README.md) · [A2 部署与验收](nightly.md) · [A5 联调记录](tc02-a5-trial.md) · [A2 权重选择与试跑](a2-model-feasibility.md) · [历史验证记录](daily-evidence-history.md) · [框架解耦审查与实施清单](daily-decoupling-review.md)

## 01 目标与当前进展

2026-12-30 [A2 正式模板](../config/a2-site.json)启用 TC-01 → TC-02 → TC-03 → TC-04。默认 Script、共享卡、FAKE。TC-01、TC-03、TC-04 沿用原模型并选用 ModelSlim 混合 W4A8，TC-02 保留 W8A8。已部署站点沿用本机清单，单镜像安装仍为单组。

[离线模拟和验收边界](a2-model-feasibility.md#离线联验)记录了四组功能、制品隔离、升级保护及历史报告复核。蓝区 A2 已完成 [TC-02 独立定时试跑](#a2-单机-tc-02-定时实跑与验包)。[其余三组镜像与权重](a2-model-feasibility.md#四组候选配置)尚待分别验收。

| 项目 | 汇报内容 |
|---|---|
| **目标** | 1. 每日使用最新源码对应的候选包验证 KV Client 核心功能，失败时可定位到版本、请求和步骤。<br>2. 在已有执行能力内，新增、停用或删除用例只改测试目录。不同环境复用同一套调度、执行、验收和归档机制。 |
| **进展** | A5 [正式定时服务](#四用例正式定时结果)已跑通 **4/5 组**。12 月 26 日 13:00 的 Script 批次 `batch.b08b6jzm` 按 TC-01 → TC-02 → TC-03 → TC-04 串行执行。Wheel 和 Mooncake 均命中缓存，四组功能与资源释放复核通过。当天 03:00 的双用例批次 [`batch.cz2vrkrz`](a5-ucm-daily.md#2026-年-12-月-26-日自动补包与去重)还验证了缺包自动补触发与去重。通用套件仍默认仅跑 TC-02。 |
| **站点状态** | A5 已不可用，保留历史配置和验证记录。最后一次已知排期为[北京时间 09:40](beijing-schedule.md)。12 月 28 日已确认触发并推进至 TC-03，缺少最终结果。蓝区 A2 当前单组 TC-02，正式看护尚未恢复。TC-05 尚未启用。 |
| **外网 A2** | 12 月 28 日手动构建并发布 A2 Nightly 第 2 版。[四组模拟批次](a2-external-daily-review.md#四组模拟批次) `batch.d5r26e9e` 实际完成选包、下载、Script 编排和归档复核，24 步、39 项断言通过。定时触发和推理使用模拟环境。连续供包、正式定时和真机读写待验。 |
| **Nightly** | [双格式读取与联验](#双格式-nightly-联验)覆盖 A2、A5 分机型发布和统一十包发布。两种格式均有真实发布记录。A2 十包已实际安装，修复后的正式包仍待实机验收。[补包与去重](#双机型补包验证)另行核对。 |
| **AISBench 功能与性能联合验证** | [A2 TC-02 Script 联合方案和证据](aisbench-performance.md)已完成离线验证。站点显式选择后默认双开，共享一次重启，功能、FAKE 外部回读和 HBM 分开复核。`batch.tpqo09wx` 从模拟缺包到一次派发、等包、交叉安装、四组执行、归档均通过。双机型 32 组状态回放及独立异常复验通过。Python 671 项、Node 17 项和原 DSH 本地回环通过。原站点配置未变，真实 A2、生产定时服务和真实盘框待验。 |
| **待决策** | [A2 与 A5 能否共用一个 Wheel](#a2-与-a5-能否共用一个-wheel)。建议先验证同包兼容性与性能，再决定是否统一。 |
| **框架解耦** | [从定时触发到验收的变更范围](daily-decoupling-review.md#从定时触发到验收的变更范围)已完成离线审查，含增删替换、环境和编排切换、验收与回退。分支实现 `52b6c69` 统一 NPU 变量名单，隔离绑定错误，复核七条缓存路径的两次启动与证据。Python 643 项、Node 17 项和两种模式的本地回环通过。真机与真实 DSH 网关未验收。 |
| **待解决** | [外部校时失败导致看护漏跑](daily-decoupling-review.md#外部校时失败导致看护漏跑)。A5 在 12 月 27、28 日凌晨均未生成正式批次。已明确需检查触发记录和业务日期，本轮未调整调度逻辑。 |
| **待实际验证** | [资源锁遗漏问题](daily-assembly-review.md#资源锁遗漏问题)共三项，涉及异常退出后的残留资源、锁冲突等待与重试、持锁状态查询。待有可用机器后验证。 |
| **真实盘框联调** | [NIDS 与 ASU 接入核对](kvclient-nids-storage.md)已对照 12 月 28 日 A5 取包版本。[存储后端解耦方案](daily-decoupling-review.md#存储后端解耦)待评审。先确认盘框接口，再验证单卡读写和 TC-02 重启回读。A5 正式四组仍用 Script＋FAKE，真实盘框尚未验收。 |

### A2 单机 TC-02 定时实跑与验包

2027-01-01，正式批次 `batch.j4mqfwj5` 使用框架 `dfa647e` 和 [Nightly 53052087950](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/53052087950)。8 卡加载完权重后，KV Client 注册主机内存报 107000，未进入写入。当天以同一官方源码 `d54e265498dfda49496e8fa041fc07ded47d0ee3` 的[隔离试包 53143894187](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/53143894187) 做对照。428 个非元数据文件中只有 `ucm/store/asu/libkv_transport.so` 不同。试包保留 UCM PIN，关闭 KV Client PIN。Wheel SHA-256 为 `d393490c573bd3f40cc148b3a9c51191ac7c20d7cd447a58540b4c3cd3aa5414`。

Linux 无卡回放和 A2 实机均已完成。隔离框架 `5ec839f` 由一次性 systemd 定时器在受理约 61 秒后启动。批次 `batch.1erupox3`，Run `543d74da-9a25-42e7-9701-54d75bcb2b68`，MiniMax-M2.7 TP8，Script 和 FAKE。写入 4/4，重启后回读 6/6。写入和回读各 558 MiB，144 个对象逐个匹配，外部缓存命中 2,304 tokens。触发到归档约 722 秒。独立复核归档得到 `verified`、`passed` 和退出码 0。容器已移除，8 张卡空闲。两次引擎退出时 Python 提示清理信号量及共享内存，未单独核查宿主机 IPC 对象。

[十包预览 53148915882](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/53148915882) 使用同一官方源码。十个目标均通过联合构建、安装和五库加载。六个昇腾目标的编译命令与 ELF 符号均确认 UCM 开启 PIN，KV Client 关闭 PIN。A2 ARM64 与上述实机试包的 428 个非元数据文件逐个比对完全一致。预览未发布，仍需用新正式 Nightly 在 A2 复验。A3、A5 尚无本次改动的真机结果。

看护在 `a907c03e` 基线上接入[按工作流校验 PIN 的规则](nightly-wheel.md#十包统一发布的接入条件)。2026 年 12 月 31 日及 2027 年 1 月 1 日的 A2、A5 历史包均通过公开制品选取与校验。离线联验覆盖新旧策略、单站取包、构建记录和错误开关拒收。Script 和 DSH 使用本地回环，未访问生产模型网关。

### 双格式 Nightly 联验

2026 年 12 月 30 日，在看护基线 `aa05d8f6` 上移植读取器 `2594cf5f`，固定[出包脚本 `40d4b5fa`](https://github.com/xiaotangyuan528/unified-cache-management/blob/40d4b5fa313de21527106e57445c4b66a4ee0421/.github/kvclient/dispatch_nightly.py)。[升级与切换](nightly-wheel.md#升级前检查)保留原有站点、用例、镜像和排期。两种格式共用选包、暂存、安装和归档入口。同一业务日混发时停止选包，已锁定的批次继续核对自己的快照。

- **真实旧包**　Windows 使用 `install.py --verify-nightly` 和工作站只读登录自动选取 12 月 30 日 [A2 001](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/52631134780) 与 [A5 001](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/52632128314)。两份均来自官方源码 `e0ce87b41531b1fd5cc4a6a7701e20b811507f85`，三份附件分别校验通过。
- **十包预览与模拟发布**　[试构建 52666122922](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/52666122922) 的十个目标来自 `c486afe404bfa149303d1d2b3976b121babb06e9`。离线替换版本元数据并重建 RECORD，保留原生文件字节。使用出包工作流的测试夹具生成联合清单、发布与回读响应。两站从同一清单各取一份 ARM64 包，核对跨轮次证据、冷缓存、命中、损坏重取和 pip 交叉安装。模拟发布编号、日期和源码字段仅供测试。
- **补包边界**　固定脚本和看护端以模拟传输回放 26 个场景。覆盖两机型缺包、回执丢失、过期或跨日、联合发布在途或已完成、缺少一个目标和回读失败。每个合法补包批次至多提交一次。无真实写请求。证书例外、同日混发和历史报告另见[取包回归](../tests/test_nightly_wheel.py)。

下表是本机 Linux 隔离回放的批次号。模拟定时上下文，执行正式入口 `scripts/daily/nightly.py`、容器启动脚本、任务和 `daily.py report --verify`。v2 使用 A2 12 月 29 日和 A5 12 月 30 日已下载的附件。v3 复用上述联合清单。用本机进程模拟站点容器、NPU、模型服务与 Master。DSH 使用实际 CLI 和本地回环网关。

| 站点计划 | v2 Script | v2 DSH | v3 Script | v3 DSH |
| --- | --- | --- | --- | --- |
| A2 | `batch.qw6m6bsy` | `batch.4k65v5_l` | `batch.jrdzja93` | `batch.wgz3c3hz` |
| A5 | `batch.uxujyvqs` | `batch.rs6kqddz` | `batch.rr2md1q1` | `batch.yjgid3hl` |

8 批均按 TC-01 → TC-02 → TC-03 → TC-04 通过，32 次运行均有安装、功能与释放记录。前两组共用本站 Wheel，后两组各自启动 Master，复用同一 Mooncake 插件。Script 未访问网关，DSH 共执行 112 次决策。另在 A2 Script 损坏 Wheel（`batch.wszhhenz`）或插件（`batch.x5nlq8ah`），另一来源的两组仍通过，两批均归档为 `incomplete`，服务退出码为 2。

独立复核确认上述 8 份归档的制品证据和缓存键一致，50 个异常样本与 36 次本地文件损坏均被拒绝。对仅篡改总清单长度的情况，[候选复核](../scripts/daily/nightly_wheel.py)与完整归档复核都要拒绝。

真实十包首次发布、两站公开下载、定时触发和 NPU 缓存写入与重启回读仍待验。此轮没有切换出包分支、发布部署包或改动站点。

#### 合入前联合复核

12 月 30 日，用看护提交 `876b90cf` 分两轮对账。以下是两份独立的发布快照，线上只发布了 v2。

- **v2 分机型**　与出包 Executor 分别取当天两站的 001。工作流 `76db5f86`，Run 及源码见上方真实旧包记录。双方独立核对的 6 份附件、构建与发布轮次、来源和摘要全部一致。
- **v3 联合发布**　与出包 Leader 共用基于试构建 `52666122922` 的离线 002 样本。核对 20 份原始归档、10 份 Wheel 和 166 个原生库文件。模拟总清单 SHA-256 为 `6da964bf85c8f6bed780ff6ad47617f82c849e8c7dcd7293f2dbf49f86f020cd`。A2 用第 1 轮构建，A5 用第 2 轮构建，第 3 轮只发布。每站只取自己的一个 ARM64 Wheel，选包、安装及归档摘要与出包侧一致。

| 站点 | v2 Script | v2 DSH | v3 Script | v3 DSH |
| --- | --- | --- | --- | --- |
| A2 | `batch.f9yrqqps` | `batch._zd_kx3n` | `batch.7g1xw5so` | `batch.e0xe3xhf` |
| A5 | `batch.zzxtbib6` | `batch.xyqg8oag` | `batch.ws0ek2dm` | `batch.vurt0j6v` |

沿用上面的 Linux 隔离环境和模拟定时入口。8 批按 TC-01 → TC-02 → TC-03 → TC-04 执行，32 次运行、312 项写入与回读检查均通过。Script 未调用网关，DSH 通过本地网关完成 112 次决策。A2 损坏 Wheel 时只通过后两组（`batch._wn7ay0a`），A5 损坏 Mooncake 时只通过前两组（`batch.twed83ug`）。两个异常批次都能复核归档，业务状态均为 `incomplete`，退出码为 2。

另回放双格式共用缓存、新号失败、在途等待和提交回执丢失。两站同时查到缺包时可能重复提交，v3 切换按[单站补包安排](nightly-wheel.md#十包统一发布的接入条件)执行。交换 A2、A5 的补包职责后各测正常回执和丢失回执，4 次回放每次都只有一个模拟请求。未真实派发或使用 NPU。

### 双机型补包验证

2026 年 12 月 29 日，看护使用[出包脚本 `5c4d910`](https://github.com/xiaotangyuan528/unified-cache-management/blob/5c4d91000f3597267ccf687d24be6ec47127cc6a/.github/kvclient/dispatch_nightly.py)分别核对最新构建和已发布制品。站点默认只读，[按需开通](nightly-wheel.md#双机型定时补包)后，只有当天确实缺包的正式定时任务可补一次。保留现有定时器、用例顺序和出包仓排期。

| 验证层次 | 结果 |
| --- | --- |
| Windows 公开取包 | 使用 `python3 install.py --verify-nightly --environment` 分别指定 `a2`、`a5`。[A2 Run 52423721420](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/52423721420) 和 [A5 Run 52424662745](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/52424662745) 均选中当日 001，三份附件校验通过。两者源码均为 `ac6a1bff16be1bfa08791b1a22c861cd4deb7bd8`，使用旧版 `legacy` 证据。 |
| Windows 新版联验 | 看护 `2c8d36d` 识别到 002 在建，未回退到 001。人工重建发布后自动选中 [A2 Run 52473235571](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/52473235571) 和 [A5 Run 52473238788](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/52473238788)。两者源码为 `4e535e464b240e9799c6088e8dd6cfc5a4c5bc74`，各自三份附件校验通过，清单摘要与 Actions 的 `manifest` 证据一致。补包入口复查均返回 `already_published`，未发出 POST。 |
| Linux 隔离回放 | 运行固定出包脚本和正式批次入口，复用 001 附件，模拟 GitHub API、定时上下文及 NPU 执行。两种机型各 16 批，覆盖补包、在建、响应丢失、并发发布、限流、跨日、旧版证据、模拟新清单摘要及异常。A2 只跑 TC-02。A5 在 Wheel 被拒绝时仍完成 TC-03 和 TC-04，归档一致、业务未完成、服务退出码 2。 |
| 内存回放 | 互换 A2 和 A5 两份 002 清单的 Run ID 并重算摘要，两边均拒绝。另用模拟制品回放缺包至验包，各机型仅派发一次。随后执行[原工作流](https://github.com/xiaotangyuan528/unified-cache-management/blob/5c4d91000f3597267ccf687d24be6ec47127cc6a/.github/workflows/kvclient-wheel.yml#L316-L333)的定时计划逻辑，两边均返回 `build=false`，看护仍认回原构建。 |
| 回归与待验 | [派发边界](../tests/test_nightly_dispatch.py)、[状态与附件](../tests/test_nightly_wheel.py)、[多源隔离](../tests/test_daily_assembly.py)纳入离线测试。`bash scripts/check-daily-offline.sh --dsh` 通过 650 项 Python、17 项 Node 测试和本地 Script、DSH 回环。新版实际 Actions 写权限、真实缺包派发及后续定时去重、真机推理和定时恢复需另验。 |

### P0 官方出包接入前核对

**2026-12-25 登记，待迁移时确认。** 开始将 KV Client Wheel 从个人 Fork 切到 `ModelEngine-Group/unified-cache-management` 发布时，先提醒用户选择下面的触发方式。当前仍用个人 Fork 取包，现有 A5 排期和站点配置保持不变。

**严重性**　如果沿用个人 Fork 的写权限，A5 无法补触发官方工作流。如果只修改共享仓库所有者，还可能让 Mooncake 取错插件。错误配置会导致凌晨任务在选包阶段结束，或用旧来源的结果代替官方包的验证。此项影响正式迁移，日常 Fork 试跑可继续。

| 正式方式 | 凭据与责任 |
| --- | --- |
| 推荐由官方定时构建并发布，A5 只取公开包 | 工作流用官方仓自身的 [GITHUB_TOKEN](https://docs.github.com/en/actions/concepts/security/github_token)，由维护者配置所需权限。A5 关闭补触发，按站点策略认证查询公开元数据，避免共用匿名额度。查询公开包无需新建具备官方写权限的令牌。 |
| A5 缺包时请求官方仓补构建 | 先确认官方接受外部派发及按日期和芯片去重。由维护者授权官方仓的 GitHub App 或专用凭据，核对 [Actions 写权限](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event)和实际读取权限。沿用当前脚本还需 Contents 和 Variables 读取权限。不能直接使用仅授权个人 Fork 的写令牌。 |

切换前逐项确认并留存证据。

- [ ] 确定官方负责人、发布时刻、时区、站点等包窗口、凭据轮换与吊销责任。仅使用公开接口时也应实测读取标签、Release 和构建记录。令牌仅在站点配置，禁止写入仓库和报告。
- [ ] 分开核对源码仓、制品仓和工作流仓。[sources.json](../config/sources.json) 的 `upstream` 已是官方源码，`owner` 仍由 Wheel 和 Mooncake 共用。先拆开制品所有者，保留 Mooncake 来源并验证其不受影响。核对 [Nightly 约定](../config/nightly-wheel.json) 中的分支、标签、版本、镜像和附件。启用补包时还须复核脚本固定提交、摘要、目标仓及日期参数。
- [ ] 验证官方当日最高有效序号、构建成功记录、源码 SHA、三份附件和 Wheel 摘要。模拟当天缺包、构建中、API 限流及权限不足。不得误触发个人 Fork、重复出包或回退旧制品。
- [ ] A5 正式定时服务在无人工输入下完成 Script 模式 TC-02 → TC-01。核对两个运行 ID 共用同一份官方 Wheel，四份断言报告全部通过。保留可回滚的站点配置。切换稳定后撤销不再需要的个人授权。

### 2026-12-26 A5 四用例正式验证

现有 A5 站点通过[正式清单](a5-ucm-daily.md#正式四用例站点)按 TC-01 → TC-02 → TC-03 → TC-04 串行执行。沿用 Script、共享八卡、关闭通知和 RC 发布。TC-01 与 TC-04 共享只读模型目录。TC-03 与 TC-04 使用同一份 `0.1.0rc4` 插件，各自安装并独立启停 Master。

[TC-04 单组实机报告](https://github.com/xiaotangyuan528/inference-regression/blob/661a13216b22dc45f032839ff36eb94d5c46c52e/docs/a5-trials.md#tc-04-的-a5-首轮通过记录)来自 `aab0e2c`，批次 `batch.db2x4gsb`，运行 `c62ff361-899e-46a3-a734-f6ffc17674f4`。成品镜像 `540e82f841f3` 在 A5 通过 Script 写入 4/4、重启回读 5/5，观测到预取完成和本次写入对象的读取。报告复核确认资源释放，退出码 0。全局 HCCL 缓冲区为 256，MoE 通信组为 1800。

本版新增 [SGLang 参数](../tasks/daily/engine_adapters.py)和 [Mooncake 整 Block 预取证据](../tasks/daily/daily_mooncake_linker.py)。同一引擎、模型、连接器与相同验收要求的用例可以复用已有绑定。正式启用仅需在[站点清单](../config/sites/a5-daily.json)固定成品镜像并指定用例顺序。通用套件、调度器、选包和资源锁沿用原逻辑。四组加等包预算 56,400 秒，服务上限 72,000 秒。[13:00 正式批次](#四用例正式定时结果)的四组均已通过。

离线核对通过 624 项 Python、17 项 Node 测试、Script 本地 11 步和 DSH 模拟网关 7 与 12 次决策。使用实际模型路径对比，原三组与 A2 的计划不变，TC-04 的配置与独立试跑一致。[临时套件测试](../tests/test_harness_boundaries.py)复制同类用例并更换编号，只在站点指定新编号，验证继承相同的绑定与判据。以上不代替 A5 定时推理或 DSH 真机验收。

#### 四用例正式定时结果

2026 年 12 月 26 日北京时间 13:00，A5 以 [4d912e1](https://github.com/xiaotangyuan528/inference-regression/commit/4d912e1b30da7310abc542d91521ea4c6c2267fb) 执行正式批次 `batch.b08b6jzm`。`kvclient-beijing-clock.service` 经 `kvclient-daily.timer` 触发 `kvclient-daily.service`。`nightly.py` 读取站点清单，`matrix.py` 调用 `scripts/run-a2-docker-daily.sh`，容器内由 `scripts/run-daily.sh` 经 Script 入口按顺序调用 `tasks/daily/dispatch.sh`。未使用 DSH 网关。

| 实际顺序 | 制品 | 运行 ID | 功能与资源释放 |
| --- | --- | --- | --- |
| TC-01 | Wheel | `a2726b83-9076-4edd-8967-2c16f0bccb2c` | 通过 |
| TC-02 | Wheel | `e90503a2-aa17-40f9-b61f-e5ec57edf43d` | 通过 |
| TC-03 | Mooncake | `a966e7ce-7d68-46f7-9706-5990a67656b4` | 通过 |
| TC-04 | Mooncake | `e03546d1-73fa-474a-9776-606530e4643b` | 通过 |

两类制品都命中本机缓存，并通过校验。GitHub 账号认证成功。TC-01、TC-02 的 Wheel 为 `0.1.0.dev20261226001+develop.a5`，源码 `c9875b04e8d1577b44735e5eeb0f39d7b0b76a0b`，构建 `51833112704`，SHA-256 为 `753c8b855c0b3913a414a1be8deb82e470b8c404b3f512bc58908df6a4210764`。TC-03、TC-04 的插件为 `0.1.0rc4`，源码 `9ab97778d52d349bc8d257a4ab346fe7ebd91959`，SHA-256 为 `2312f8b693b417cab8f6e2dcd793a5265e9ab74401d994a078df6357d9c5f892`。

现场归档为 `/home/kvclient-daily/2026-12-26/daily-130000-b08b6jzm/summary.json`。用 `python3 /opt/inference-regression/daily.py report --batch batch.b08b6jzm --verify --service` 复核，`trial=false`，`executionPolicy=assigned`，四组均在 `functionalEvidence` 和 `resourcesReleased` 中。定时器与服务日志均匹配，`caseStatus=passed`，服务退出码 0。通知关闭，未发布 RC。`localRecovery=unconfirmed`，本批没有验证本地故障恢复。

#### 恢复每天北京时间 03:00

[部署包 tc02-a2-20261226.3](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261226.3)固定到 [52c8c5b](https://github.com/xiaotangyuan528/inference-regression/commit/52c8c5bd13847ac239013a6ccfa674c51e6e973a)。相对 13:00 验收版本，只调整 A5 目标时刻及升级所需的版本登记、下载入口和文档。四组清单和任务执行逻辑保持不变。8 个发布附件均已从公开地址下载校验，`update-tc02.pyz` 的 SHA-256 为 `7dc8b77c206c0177c04686029d4382b88ddae61c97e5d6d519c3407991806019`。

离线回归通过 624 项 Python 测试、17 项 Node 测试、Script 本地 11 步、DSH 模拟网关 7 和 12 次决策。隔离 Linux 中分别通过 `update-tc02.pyz` 和 `install.py --upgrade` 从 `4d912e1` 升级，模拟系统服务与设备，核对旧时段登记保留、次日 03:00 排期、四组同批执行和版本回滚。

A5 现场于北京时间 2026 年 12 月 26 日 14:19 通过 `--site-plan a5-daily` 升级到 `52c8c5b`，四组成品镜像与模型均通过核对。Script 顺序仍为 TC-01 → TC-02 → TC-03 → TC-04，通知关闭。`apply-a5` 完成调度备份并返回 `BEIJING_TIMER=waiting Beijing 03:00 target 2026-12-27T03:00:00+08:00`。主机当时快 28,794 秒，预计显示 10:59:54。当时仅确认了排期。

#### 12 月 28 日切换至北京时间 09:40

12 月 27、28 日 03:00 触发窗口内，`kvclient-beijing-clock.service` 日志均记录可信校时失败。上次登记日为 `20261226`，两次均未生成正式批次。日志无法区分代理、网络、证书或时间响应异常。

12 月 28 日 09:38:24，A5 在框架 `52c8c5b` 上单独[切换补偿调度](beijing-schedule.md)。主机当时快 28,794 秒。09:40 已记录 `DISPATCHED=20261228`，下次目标为 12 月 29 日 09:40。正式服务通过 GitHub 身份核验，选中[当天构建](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/52175962396)的 A5 Wheel，源码 `918769fdac873e0a9e289afa08d510d44660b0e3`。

Script 批次 `batch.8o1ep32o` 的报告位于 `/home/kvclient-daily/2026-12-28/daily-094000-8o1ep32o/summary.json`，TC-01 运行 ID 为 `8edce151-dff4-42c4-ae3b-c631a6e8ebc4`。现场日志已显示运行至 TC-03 并启动配套 Master，未取得四组最终报告。

离线预览仍按 TC-01 → TC-02 → TC-03 → TC-04 执行。Linux 回归通过 625 项 Python 测试（含 23 项调度测试）、17 项 Node 测试、Script 本地流程和 DSH 模拟网关。A5 使用 Script，未在现场运行 DSH。

#### 四用例版部署记录

[四用例版 tc02-a2-20261226.2](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261226.2)固定到 [4d912e1](https://github.com/xiaotangyuan528/inference-regression/commit/4d912e1b30da7310abc542d91521ea4c6c2267fb)。8 份附件已从公开地址回读核验。升级器 SHA-256 为 `c4356cf5733709d83f27cda50c12806561d871b36263153b8ffcf01210db2996`。[引擎和连接器适配](https://github.com/xiaotangyuan528/inference-regression/commit/fa87924f91042b01c52644fdb8794ea449557013)与[清单启用](https://github.com/xiaotangyuan528/inference-regression/commit/f2398455b90f45da162ba3f23c10d50f049f4e04)独立提交。后者只在一个站点配置中增加成品镜像和用例编号，另两处为测试。

在隔离 Linux 中分别通过 `update-tc02.pyz` 及 `install.py --upgrade` 从三用例版 `74a10fb` 升级并回滚。两条路径都复用原调度器并保留站点凭据。模拟系统服务、设备和引擎，使用已有 Wheel 和插件，各取一次，四组按指定顺序生成独立报告。故意让 TC-03 的容器退出后，TC-04 仍完成写入、重启与回读，批次保留未完成状态。

A5 已通过升级器从三用例版升级，现场核对四组固定镜像和权重，`SITE_PLAN=a5-daily` 指向 `4d912e1`。生效顺序为 TC-01 → TC-02 → TC-03 → TC-04，沿用 Script 共享八卡。`kvclient-beijing-clock.service` 显示 `active enabled`，目标为北京时间 `2026-12-26T13:00:00+08:00`。随后按该排期完成[正式验收](#四用例正式定时结果)。

#### 三用例版部署记录

[13:00 部署包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261226.1)固定到 [74a10fb](https://github.com/xiaotangyuan528/inference-regression/commit/74a10fb9dd8212d446d4641e1b2f2073c7cfebc9)。8 份附件均从公开地址回读并通过 SHA-256 核对。升级器摘要为 `729d4b754e00e089738a71ca8a58da73fa52fb928b788b526a31cebf80bbe67e`。发布前后分别验证了 `update-tc02.pyz` 和 `install.py --upgrade`，均能从 `88d21939` 应用正式清单并回滚。在隔离 Linux 中使用既有 Wheel 和插件、模拟设备与系统服务，按 13:00 登记顺序复核三组，Wheel 和插件各取一次。617 项 Python 和 17 项 Node 测试通过，Script 本地 11 步和 DSH 本地 7、12 次决策通过。

A5 现场于北京时间 11:48 核对三组成品镜像，权重依次为 475.25、214.92、314.87 GiB。服务时限 72,000 秒。站点及调度器分别备份，调度服务返回 `BEIJING_TIMER=waiting Beijing 13:00 target 2026-12-26T13:00:00+08:00`。当时主机快 28,795 秒，预计本机显示 20:59:55。未改整机时间。

### 2026-12-26 A5 三组联调的显存交接

独立试跑包 `34c1d0d` 的共享 Script 批次 `2026-12-26/trial-093259-wz9lcu0a/summary.json` 中，TC-02（`369561e6-f234-4390-a05a-40213d11818d`）和 TC-01（`d7bfc798-1419-4238-81c8-79707e080cf9`）使用同一份 A5 Nightly `20261226001`，两组功能证据通过。固定 Mooncake 插件 `0.1.0rc4` 校验成功。TC-03 在重新分配显存预算时返回 `preflight/incomplete`，没有启动本组 Master 和推理容器。整批退出码 2。

TC-01 容器退出后八张卡的进程数均为零，0 号卡空闲显存从 11,665 MB 增至 TC-03 预检时的 13,221 MB，仍低于 50,000 MB。稍后复查为 125,756 MB。现场未记录恢复所需秒数。共享容器退出与显存恢复有时间差，[通用交接检查](daily-assembly-review.md#共享卡显存交接)在下一组正式分配前按需复查。保留原资源锁、显存门槛、预算和最终预检。随后 [`trial-102734-1jx4wzzv`](a5-assembly-trial.md#2026-12-26-三组同批通过) 复验通过。进入 TC-01 前复查 1 次，耗时 1.414 秒。进入 TC-03 前复查 5 次，耗时 16.63 秒，八张卡中最低空闲显存从 11,662 MB 回升至 125,609 MB。TC-03 重启和回读完成，三组功能证据和资源释放均通过复核。联调时未改变正式双用例排期。

### 2026-12-26　A5 正式定时自动补包和去重通过

正式站点 `88d2193` 的 [03:00 档批次](a5-ucm-daily.md#2026-年-12-月-26-日自动补包与去重)在缺包时主动触发[构建 51833112704](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51833112704)。TC-02、TC-01 按 Script 顺序使用该构建发布的 A5 Wheel，业务检查、资源释放、定时来源和归档均已核实。06:20 才启动的 [GitHub 定时任务](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51856634168)检测到当天已有包，跳过构建和发布。本轮仅覆盖正式站点已启用的两组。其后的[三组混合制品联调](a5-assembly-trial.md#2026-12-26-三组同批通过)独立记录。

### 2026-12-25　A5 正式定时双用例通过

[11:10 验证版](https://github.com/xiaotangyuan528/inference-regression/blob/9f20b42278ad8c695b67533f22d0f517e365706e/deploy/daily/beijing_schedule.py)使用正常的 `kvclient-beijing-clock.service`、`kvclient-daily.timer` 和 `kvclient-daily.service`。现场 [`batch._5tpbdfr`](a5-ucm-daily.md#2026-年-12-月-25-日持续看护的账号取包验证) 确认账号认证、当日 A5 Wheel、TC-02 → TC-01、资源释放与归档。两组使用 `0.1.0.dev20261225001+develop.a5`。脚本模式的定时来源和服务日志均核验通过。共享执行、通知关闭，未验证 DSH、故障恢复、通知或 RC 放行。

通过后，[提交 88d2193](https://github.com/xiaotangyuan528/inference-regression/commit/88d2193971e3b0b5eab8e31ee51d9c3cb6a827b4) 将 A5 的 `A5_TIME` 从 11:10 改回 03:00。升级包和首次安装器使用[同一版框架](../config/deployment.json)。已核对 8 个公开附件，并[演练两种升级入口](a5-ucm-daily.md#隔离环境回归)。后续版本可从该提交升级，见[可升级版本清单](../config/upgrade-bases.json)。

北京时间 12:31，A5 已升级并[确认新目标](a5-ucm-daily.md#2026-年-12-月-25-日恢复凌晨排期)为 2026 年 12 月 26 日 03:00，业务日为 `20261226`。沿用原服务和固定镜像，未调整整机时间。

### 2026-12-25　首次调度停在选包阶段

A5 正式服务已收到调度。Script 批次 `batch.94c6sa33` 因 GitHub 匿名额度耗尽退出，未启动两个用例。当天 A5 Wheel 于北京时间 06:31:54 发布，晚于 03:00 起算的默认 50 分钟等待窗口。[现场证据与制品摘要](a5-ucm-daily.md#北京时间调度现场记录)分别记录了正式调度、倒计时试跑和工作站验包。

看护侧提供[只读取包](nightly-wheel.md#定时服务使用只读账号)和[双机型定时补包](nightly-wheel.md#双机型定时补包)。站点一次性验证账号并保存独立令牌文件。每日服务非交互读取令牌，令牌内容、路径和补包开关均不传入用例。校时服务、原有定时器、推理模式与用例清单不变。

| 模块 | 职责 |
| --- | --- |
| `candidate_inputs.py` | 核对正式定时触发、A5 站点、Nightly 和显式开关。联调、手动及检查只读 |
| `nightly_wheel.py` | 区分包不存在、已发布但构建未结束、限流与校验失败。当日最新包在整批中固定 |
| `nightly_dispatch.py` | 复用固定版本的出包脚本查重。只有确认缺包且未在构建时才派发，记录回执，禁止重发不确定的写请求 |
| `nightly_github.py` | 校验账号与凭据文件，用 GitHub 服务器时间计算限流等待，记录脱敏额度信息 |

A5 站点示例允许等待 5 小时，每 10 分钟查一次。已有站点通过 [nightly-window](nightly-wheel.md#等包窗口) 备份后更新。模拟 03:00 开始、06:31:59 构建成功，06:40 取到当日制品。只读实查确认了当日已发布，未发送真实派发请求。A5 [现场批次 `batch._5tpbdfr`](a5-ucm-daily.md#2026-年-12-月-25-日持续看护的账号取包验证)已确认账号认证及 18,000 秒等待窗口、600 秒轮询间隔。该批查询时已有包，实际补触发见 12 月 26 日记录。

### 2026-12-24　安装前核对北京时间与正式看护排期

现场已确认补偿服务为 `active enabled`，首次目标为北京时间 2026-12-25 03:00。A5 正式框架仍为 `ce18f9a`，与当时的 `main`（`16af2c5`）仅有两份文档差异。补偿脚本 `976ad8e` 独立部署。详见[排期记录](a5-ucm-daily.md#北京时间调度现场记录)。

[独立调度脚本](../deploy/daily/beijing_schedule.py)可在框架安装前预览。安装后显式启用，时钟正常时复用原定时器，存在偏差且取包日一致时由独立服务计算倒计时。原定时器仍触发 `kvclient-daily.service`，按站点策略运行 `nightly.py` 和 Docker。A5 站点使用 Script，按 TC-02 → TC-01 串行执行。脚本不改整机时间、用例、镜像、制品选择或发布规则。停用和日志查询见[操作说明](beijing-schedule.md)。

[调度回归](../tests/test_beijing_schedule.py)覆盖跨日、重复设置、旧倒计时、临时试跑、校时失败和重启恢复。Linux 离线检查通过 495 项 Python、17 项 Node 测试以及 Script 和 DSH 回环。用 A5 已安装版本 `ce18f9a` 隔离演练主机快 28,796 秒的情形。模拟北京时间 03:00 启动原定时器，再进入次日等待。用 12 月 24 日第 2 版真实 Wheel 验证同批取包和两组流程。systemd、Docker、NPU 和推理使用模拟实现。后续 Script 双用例已于 12 月 25 日 11:10 在 A5 定时实跑通过。DSH 真机和 RC 放行仍待分别验证。

### 2026-12-24　A5 双用例每日看护

TC-01 第二轮 `694023aa-9a8f-4515-8902-e46dcc073d11` 复用首轮成品镜像。两轮的 Script 模式、镜像 ID、Wheel 版本与摘要一致，写入 5/5、回读 6/6，均通过。依据见[两轮独立试跑](tc01-a5-trial.md)。

已有站点通过 `--add-case` 追加本机已具备模型与镜像的 Wheel 用例，原 TC-02 的配置和运行顺序保留。新站点可使用[同一份站点配置](../config/a5-ucm-site.json)。更新程序预先检查两组，失败时保留原配置。启用后手动和定时共用 `kvclient-daily.service`、`nightly.py`、Docker 入口和容器内的 Script 工作流。TC-02 用 TP8 逐层读写，TC-01 用 TP1、DP8 整 Block 读写。两组各自挂载权重、重启、回读、归档。

离线回归通过 478 项 Python、17 项 Node 测试及 Script、DSH 回环。隔离 Linux 环境用 12 月 24 日第 2 版真实 Wheel 验证首次安装、从 `1732041` 升级和重复追加。Docker、NPU 和推理服务使用模拟实现。两组一次选包、各自安装，形成两个运行 ID 和四份业务报告。故意让 TC-02 容器启动失败后，TC-01 继续执行，整批记为未完成。详见[验收范围](a5-ucm-daily.md#验证记录)。

[A5 现场升级](a5-ucm-daily.md#验证记录)已完成。站点从 `1732041` 升至 `ce18f9a`，返回 `CASE_ENABLED=TC-01`。两组的每日指派与实际启用顺序一致，和仓库示例的 9 项摘要全部相符。两分钟倒计时实跑后已核对两份 Wheel 清单及四份断言报告。共享八卡，通知关闭，长期定时首轮、DSH 真机执行和 RC 放行尚未验证。出包仓、其他站点和放行范围保持原状。

### 2026-12-24　A5 的 TC-01 通过独立试跑

运行 `3867c88b-b5ba-4b75-b5bf-2e5d9b37e4a6` 在八卡共享环境执行 DeepSeek-V4.1-Flash，TP1、DP8。UCM 经 KV Client 在 FAKE 后端整 Block 写入通过 5/5 项，重启回读通过 6/6 项。两次回答均正确，外部缓存命中，加载字节增加，读到本轮写入的对象。六步合计 18 分 38 秒。详见[通过依据与成品镜像复跑](tc01-a5-trial.md)。

TC-01 使用独立试跑包，TC-02 使用站点服务。两轮的制品摘要一致。后续[两组同批通过](a5-ucm-daily.md#两分钟倒计时双用例同批通过)，TC-02 继续使用原镜像。

### 2026-12-24　A5 的 TC-02 通过 Nightly 功能回归

站点升级至 `1732041ac820`，保留固定镜像。一次性倒计时触发 `kvclient-daily.service`。Script 选中当日 A5 第 2 版，校验并安装 Wheel，完成首次启动、逐层写入、重启和回读。运行 `490384c4-6889-4865-876b-67b987ba8264` 返回 `DAILY_STATUS=passed`、`SERVICE_EXIT=0`。详见[制品和步骤耗时](tc02-a5-nightly.md#现场验证记录)。

首次凌晨执行因显存不足提前结束。本次通过来自后续倒计时复测。当时主机时钟快约 8 小时，尚未安装时间补偿服务。共享资源、通知关闭，本轮不用于 RC 放行，也未验证 DSH。

### 2026-12-24　统一安装与定时入口

- [安装器](../install.py)在生成 Release 时固定 Git 提交和归档摘要。`--upgrade` 复用[同一升级程序](../deploy/daily/update_tc02.py)，接受[受支持基线](../config/upgrade-bases.json)，保留本机模型、镜像和运行策略。新装和升级均可显式选择 `--nightly`。仓库根目录的源码是模板，站点下载 Release 附件。
- 看护由 `kvclient-daily.service` 读取站点配置，交给 `nightly.py`、Docker 宿主入口和容器内 `run-daily.sh`。Script 直接执行用例步骤，DSH 按运行状态逐步选择动作。`daily.env` 中的 `UCM_DAILY_WHEEL_CHANNEL=nightly` 打开当日取包，[站点环境](../config/nightly-wheel.json)选择芯片，[当日版本选择](../scripts/daily/nightly_wheel.py)按整数序号取最新公开包。默认保留只读查询。仅 A5 正式定时站点可单独开启缺包派发。
- [定时部署](tc02-a5-nightly.md#从手动联调到每日运行)使用原服务。站点显式启用后按北京时间 03:00 执行。先核对时钟、覆盖配置和服务状态，备份后迁移旧模板。保留既有每日清单，仅执行 TC-02。
- 离线验证通过 460 项 Python、17 项 Node 测试和编排回环。新入口已只读取得下述 A5 Nightly。A2、A5 与 Script、DSH 四种组合预览均只选择 TC-02。已复核包内 425 条记录、五个运行库、注册接口和工具排除项。A5 升级与倒计时触发已另行实测，长期出包和看护调度仍需各自留证。

**部署包演练**　在临时 Linux 文件系统里，用同一份安装包分别首装和从 `0ef6d52e` 快进升级。检查安装器、手动复验脚本和升级器携带的目标一致，11 个允许的旧版本均为目标的祖先。升级保留固定镜像、权重映射和代理。模拟系统时钟快 8 小时时，激活步骤停止。恢复正确时间后，旧版 01:00 模板和已结束的临时倒计时切换到 03:00。

两次模拟批次在第一次选包时缺包，虚拟时间推进 300 秒后读取 12 月 24 日 A5 第 2 版公开附件。首装 `9f9ee762-b5af-4507-804f-7d1dd0332c24`、升级 `4569ff01-09d2-4d1e-bd4f-65c8598fed94` 的 Script 流程均完成六步并生成报告。持续缺包时定时路径共查询 11 次，手动和预检各查一次，资源不足时零次。只用真实包文件验证下载交接和归档，系统服务、Docker、模型、NPU、缓存及其响应均为模拟，未在 A5 上执行。

### 2026-12-24　首次定时执行和 A5 取包复核

- 北京时间 03:00 的一次性定时器触发了 A5 站点的 Script 服务。批次 `batch.lyf6xoka` 记录八卡剩余显存约 7,138～10,113 MB，低于每卡 50,000 MB 要求，取包前停止。未取得本轮推理、回读或通知证据。主机时钟当时快约八小时，临时倒计时不能替代长期校时。
- 当日 GitHub 定时构建延至 06:26 启动，构建工具失败。出包侧修复后，10:39 的[外部触发](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51493390931)在 10:45 发布 [A5 第 2 版](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-nightly%2Fa5-develop-20261224-2)。消费端复核官方源码 `ca0eb894b6d6`、版本 `0.1.0.dev20261224002+develop.a5` 和 Wheel 摘要 `5296e44e748ec782b1bbdfb19959bbaa9d2d5e08760bed69c7235c4d95923c66`。该包发布晚于本轮触发，不能计入凌晨的用例结果。
- 合并检查使用隔离 Linux 运行 `bash scripts/check-daily-offline.sh --dsh`，450 项 Python 和 17 项 Node 测试通过。TC-02 DSH 回环完成 7 次决策，扩展用例的 Script 与 DSH 回环也通过。未调用真实网关、Docker 或 NPU。

### 2026-12-23　按发布记录读取当日 Nightly

[出包与看护审查](nightly-wheel.md)覆盖官方源码、独立 Workflow、发布附件和安装后的文件。个人 Fork 的 Actions 已恢复。[A2 构建](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51230180636)与[A5 构建](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51242292545)均取自官方 `eb325cc53909`，按环境独立编号。A5 保留 UCM 的 PIN，仅关闭 KV Client 运行库的 PIN。官方源码和缓存槽位数未修改。

A5 取包按北京时间查公开预发布，校验本轮工作流、目标和摘要，实测三份公开附件与构建原件一致。已复核 17 个原生库和导入入口。安装器和升级器均能选择 Nightly，脚本和 DSH 分别进行本地回环验证。真机手动联调、真实定时触发、DSH 网关和通知送达均需独立留证。

[联调工具包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261223.1)已发布，八份附件的 SHA-256 均与本地原件一致。公开版安装器匿名下载 `0.1.0.dev20261223001+develop.a5` 并通过静态验包，三个旧版站点在隔离环境完成模拟升级，详见[操作与验收说明](tc02-a5-nightly.md#在-a5-上执行)。

### 2026-12-22　Wheel 后端范围与启用条件

当前用官方 UCM `develop` 的候选 Wheel 验证 KV Client＋FAKE，通用套件默认只启用 TC-02，站点显式指派的范围另计。`feature_26A_kvclient` 的 HCCP 动态加载能力还在测试。等该能力合入官方 `develop` 后，再从合入后的提交构建同一份支持 FAKE 和真实 ASU 的 Wheel。

届时蓝区在无盘框算子的环境中验证 FAKE。绿区下载同一 SHA-256 的 Wheel，另行加载黄区配套算子，验证真实盘框读写。两种后端分别验收。详见[分阶段出包、取包与验收方案](kvclient-wheel-backends.md)，其中列出了重新启动改造的条件、改动范围和回退步骤。

### 2026-12-22　按站点组装用例

本轮合入 [`codex/harness-composition` 的七个提交](https://github.com/xiaotangyuan528/inference-regression/compare/4a0168886a1194a270bc6780b2cdc2cd95ff38e9...e3207c71c9786f936ee14cfa53edd7847324e0bf)，保留主线的后端范围。既有 RC 选包和指定版本复验保持可用。后续 Nightly 接口见上方记录。合入代码不会更新已安装站点、启用定时器或放行 RC。

**制品与通知（2026-12-22）**　[打包工具](../scripts/daily/package_tc02.py)按用例携带所需可信摘要。只跑 TC-02 时不依赖插件清单。首次部署由[通知渠道](../scripts/daily/notification_channels.py)决定凭据输入，本地归档不能替代送达回执。[框架部署工具](../config/deployment.json)统一安装、手动运行和升级的下载版本，详见[部署入口核对](nightly.md#指派制品与通知)。本阶段保留既有候选包选择和校验方式，Fork 出包、补构建与发布流程另行维护。原有 A5 实测仍是旧版结果。

**重复动作与题库（2026-12-22）**　[场景](../tasks/daily/scenarios.py)为重复步骤分配独立 ID、引擎日志和交接材料。题库按题隔离请求和判定，宿主机复核原始回答及写入来源。Linux 离线验证中，临时 TC-06 通过 Script 顺序执行和 DSH 本地网关回环，覆盖两次重启回读及独立校验。TC-02 仍为默认单题、单次重启。见[接入示例](../testcases/README.md#重复步骤和多题用例)和[反例测试](../tests/test_composed_actions.py)。本轮未在 NPU 上运行。

**用例组装与站点指派（2026-12-22）**　[指派表](../config/examples/assignments.yaml) 决定站点运行哪些用例及采用 Script 或 DSH。未配置的站点沿用原清单。套件提供用例规格，环境按权重与并行度提供镜像和启动参数，[组装器](../scripts/daily/assembly.py) 为每批每组创建独立执行实例。用例声明写入、外部命中等业务要求，Connector 适配器提供原始指标和必需证据。用例摘要与部署摘要分别记录，临时选择不影响定时指派和 RC 范围。详见[站点配置](../testcases/README.md#一份清单指派到不同站点)。

**共享显存验收修复（2026-12-22）**　每个用例按同一批设备快照计算启动预算和预留量。站点验收从 `execution.json` 校验过的 `sharedHbm` 复算本轮参数，再核对计划摘要、运行参数、业务证据及资源释放。共享运行的功能结果可单独核对，仍禁止正式验收和 RC 放行。未记录预算的历史共享归档不补写证据。见 [显存回归](../tests/test_resource_plan.py)。

### 2026-12-22　候选包、系统服务与扩展用例

- **实机进展**。A5 日志中 `kvclient-daily.service` 已正常退出，`TC-02=0`、`DAILY_STATUS=passed`、`NOTIFICATION=disabled`。该片段缺少包清单、批次号和触发来源，不能归入某一新版本或计作凌晨自动触发。
- **出包边界**。个人 Fork 的 [KV Client 构建入口](https://github.com/xiaotangyuan528/unified-cache-management/commit/ff5988e3926da9a19cf25f8ce3437bd8525e273e) 使用干净的 `kv_semantics` CMake 默认值。Fork 主任务返回 Actions 禁用时，由[补构建工作流](../.github/workflows/kvclient-wheel-recovery.yml)核对标签和源码提交后出包。[rc16 构建记录](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50956003950)与[下载页](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc16)对应上游 `7c9da9bf`。上游再次合入后，日常任务要求匹配新提交的包，显式复验仍按指定版本执行。
- **部署和验收**。新装、升级、单次运行共用[可信清单目录](../config/wheel-replays.json)与[已验证基线](../config/trial-candidates.json)。[操作说明](tc02-download.md#站点验收与恢复)给出单次复验、故障演练、服务日志与定时证据核对。共享卡、固定包和关闭证书检查的批次均不用于正式放行。
- **扩展验证**。[临时分组](../testcases/kvclient/groups.yaml)与[每日清单](../testcases/kvclient/suite.yaml)分开。已核对 rc16 对应的 vLLM 整块回调、SGLang Direct Linker 批量写和逐层读接口。镜像、权重和回读证据仍需实机验收。
- **改造前基线**。Linux 上执行 `bash scripts/check-daily-offline.sh --dsh`，384 项 Python、17 项 Node 测试通过，含[服务日志与调用身份核对](../tests/test_nightly.py)。DSH 本地回环按 TC-02 和扩展示例分别执行 7 次和 10 次决策。未访问现场模型网关。操作指南和服务验证区分脚本与 DSH 证据。

### 部署包交付与复验

[解耦版部署包 20261222.2](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261222.2) 固定框架提交 [31dc5e7](https://github.com/xiaotangyuan528/inference-regression/commit/31dc5e7973c2f760bd5e02599010b14af836bc58)。本次仅交付看护框架及其部署工具，Fork 出包流程由另一项工作维护。候选包源配置、选包和补构建入口、GitHub 工作流均与基线 `4a01688` 相同。每日仍只启用 TC-02，未启动定时器、发送通知或放行 RC。

| 验证项 | 结果与边界 |
|---|---|
| 下载与一致性 | 两次从干净提交生成的 8 个文件逐字节一致。发布后匿名下载核对了全部附件。空目录执行 `install.py --download-only`、本地归档校验和升级器 `--verify-only` 均通过。安装、手动和升级入口使用同一份框架提交 |
| 站点演练 | A2、A5 各验证新装、独立手动、旧版升级 3 条路径。手动入口默认使用已有 rc13，显式复验可使用 rc16。未固定版本的站点仍按上游提交选包。演练使用本地已有 Wheel 和模拟设备，故意在 Docker 调用边界停止，不能计为 NPU 推理通过 |
| 现场待验 | 在目标机上核对启动、真实写入、重启回读和本轮报告。A5 共享预算按现场设备快照计算，历史实机成果见下文。真实定时触发、DSH 网关和通知收件各自验收 |

[SHA256SUMS](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261222.2/SHA256SUMS) 文件本身的 SHA-256 为 `760ff0ecccae6f1c6681b2a98669e0d1f91c270b13a7c234516294c68cad1d48`。具体命令见[操作说明](tc02-download.md)。

#### 历史部署包 20261222.1

[部署包 20261222.1](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261222.1) 对应框架 [10c654b](https://github.com/xiaotangyuan528/inference-regression/commit/10c654ba010931f49367d4d2a3ed650e210425ce)。它与候选 Wheel 各自版本化。安装器、手动脚本和升级器引用同一份框架代码。已从发布页匿名下载，8 个文件的摘要均一致，独立安装器 `--download-only` 拉取的归档和更新包内 Git bundle 也已核对。

| 核对项 | 结果和边界 |
|---|---|
| 首次安装与手动入口 | A2、A5 配置均能选择 rc16 的真实清单和 Wheel，运行到 Docker 调用。验证使用隔离 Linux 和模拟系统服务、机器、设备与容器边界 |
| 旧版升级 | 从 20261221.3 先只更新框架，模型路径、镜像、站点配置、原服务单元均保留。单次选 rc16 不改站点的 rc13。显式固定 rc16 后版本和摘要一起更新 |
| 失败恢复 | 在隔离环境中调用 `daily.py drill`，预期失败后同配置服务成功，报告给出 `localRecovery=confirmed`。用例结果和系统日志使用测试数据。手动来源时 `timerJournal=false`，仅触发时间有效且同次调用的批次路径和终态匹配时为真。换成别的批次日志，报告拒绝确认服务成功 |
| 现场剩余验证 | A5 对 rc16 做功能复验。另记真实定时服务的批次号、来源、使用的候选和演练后恢复结果。核对是否收件前不要把关闭通知算作送达 |

现场操作见 [A5 复验入口](tc02-a5-trial.md#已安装站点一次复验) 和 [站点验收与恢复](tc02-download.md#站点验收与恢复)。本阶段不自动开定时器、不通知、不发布正式版本。

### 2026-12-21 晚间　A5 使用 rc13 通过，日常出包切换到独立 KV Client 构建

- **实机证据**。脚本运行 `c1bcca7f-82b0-4987-97f8-5b4ec9a0f878` 对应 `daily.KLMJL9Qr` 的 `output/wheel-result.json` 和两阶段 `test-report.json`。本轮使用官方源码 `9ab97778` 构建的 rc13，退出码 0，未发通知。详见[晚间问题清单与验证证据](tc02-a5-trial.md)。不据此推断定时服务、DSH、真实盘框或 rc14 已通过。
- **生产候选包**。个人 Fork 出包分支 [codex/kvclient-pinned](https://github.com/xiaotangyuan528/unified-cache-management/commit/217140f59c614c0e4d56ee4474f0cda44fb6e5ae) 从同一提交构建 UCM 和独立 KV Client 产物，只有后者显式关闭注册优化。rc14 补构建通过，`delivery.py --verify` 从源码 `d157c5d6` 定位并校验已发布的候选。标签未出现主运行的原因仍需跟踪。
- **安装与手动复验**。[安装器](tc02-download.md) 支持 `--environment a5 --pin-tested-wheel --run`，站点按固定清单复验，实际运行重新获取共享显存快照。普通每日站点默认仍按上游提交选包。安装不主动开启定时器。已有站点保留原策略。
- **无卡验证**。隔离 Linux 中 `bash scripts/check-daily-offline.sh --dsh` 完成 365 项 Python、17 项 Node 测试及两组 DSH 本地回环，回环各含 7 次和 10 次决策。实际 rc13 文件和模拟设备用于检查 A5、A2 的离线安装、预检、系统服务调用和失败退出至 Docker 边界。使用 `--check` 只确认运行条件。

### 2026-12-21　A5 诊断版功能回归

框架 `db186db` 使用诊断版 `0.0.0rc121` 在 A5 950PR 八卡共享环境按 script 执行 TC-02。运行 `91dd0b38-260d-4bd6-8d8e-306770fae5b4` 完成取包、安装、启动、写入、重启、回读，`DAILY_STATUS=passed`，退出 0。见[诊断版与标准候选对照](tc02-a5-trial.md)。未启用通知。独立诊断包的结果不计作原版 RC、正式定时或 DSH 验收。已在随后的 rc13 复验中使用相同模型、镜像和断言。

### 2026-12-21　A5 写入与回读证据

A5 共享八卡脚本试跑 `3f6bf20e-f39e-4bd2-b28a-0b6a887d89d6` 使用 [KV Client 分支修复](https://github.com/xiaotangyuan528/unified-cache-management/commit/c40cdcfcc528cf5b9d751676171c3e21102a5b9e) 和临时版 `0.0.0rc121`，首次启动、写入 4 项检查及重启成功。回读 HTTP 200，文件访问事件溢出，整轮未完成。已在 Linux 复现并改为每个写入对象只观测首次读取。详见 [A5 对照记录](tc02-a5-trial.md)。后续 rc13 已按原始源码独立构建并复验。

### 2026-12-21　A5 主机内存注册

A5 脚本试跑 `9a581b79-c1b3-4712-b512-06cd3a6a04bf` 确认 `e529dc2` 的字符串命名空间和逐层配置均生效。该轮故障为 KV Client 注册 532480 字节主机内存时 CANN 返回 107000。rc10 与 rc11 都调用 HostRegisterV2 和 HostGetDevicePointer。新增同镜像独立探针，区分内存申请、注册、获取指针及释放。此时尚未验证缓存读写。

### 2026-12-21　A5 存储初始化

A5 脚本试跑 `6e8c1aca-edb8-42b5-83d0-12cbb337ecb3` 已加载 54 个分片，报告可用 KV 缓存 76.39 GiB。UCM 的 AsuStore 拒绝列表类型的命名空间，调用在首次推理前停止。已更新 FAKE 模板及启动前校验，独立验包与每日任务使用同一模板。见[复测记录及源码](tc02-a5-trial.md)。11 项相关离线检查通过，下一轮现场已越过命名空间检查。

### 2026-12-21　共享回归、验收与故障隔离

- 在脚本和 DSH 共用的 Docker 宿主机入口，启动前按卡复查设备型号、空闲 HBM 与进程。退出后确认本轮容器已删除，并核对进程集合。共享模式允许原有进程结束或增加显存，不处理其他进程。出现新的未知 PID 时不能证明资源已释放。下一条用例仍须独立通过启动前检查。
- `daily.py report --verify` 依据归档的计划、实际启动参数、业务断言、候选包和资源快照逐条复核。共享批次可保留功能通过证据，正式验收与 RC 均要求独占。脚本试跑不计作 DSH 验收。未找到会话、只有计划没有运行记录时不计通过。
- 已完成 157 项 Linux 离线回归。覆盖已归档报告重验、进程冲突、缺少设备证据、插件下载或启动异常与故障用例隔离。模拟场景只说明控制逻辑，实际卡占用与恢复需在目标宿主机复核。

### 2026-12-21　候选包补发与 A5 复测

- 蓝区 UCM Fork 中的 Wheel 标签已有提交，但未查到对应的推送构建。已通过[只读 ARM64 构建](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50718556360)补齐 [Wheel rc11](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc11)。实测匿名下载并校验该 Wheel 和 [Mooncake 插件 rc4](https://github.com/xiaotangyuan528/Mooncake/releases/tag/kvclient-mooncake-0.1.0rc4)，两者均对应官方 KV Client 提交 `9ab97778d52d349bc8d257a4ab346fe7ebd91959`。这两份候选配套供不同 Connector 使用，未放行周版。
- 新增蓝区补构建流程。只有获授权的出包入口才能在标签缺少触发记录时调用。先核对标签、源码和工作流，再校验构建产物，上传完整后发布测试预发行版。已运行、已失败或已取消的原任务均不由补构建替代。绿区继续只读下载。生产者异常按仓库隔离。
- A5 手动脚本批次 `71382605-5b8a-42e6-9cb5-e872ead86739` 在关闭专家并行后切换到了 Triton 路径，BF16 输入触发了 SwiGLU 编译异常。已在 A5 派生镜像中加入[上游单行修复](https://github.com/vllm-project/vllm-ascend/commit/06aac4532fc338f4db85c4cc71a0d84074de5f15)的构建步骤，核对原版与修复版摘要，并用两批现场日志分别复现两种故障分类。27 项离线回归通过。A5 运行仍需验证，详见[现场记录](tc02-a5-trial.md)。
- A5 手动脚本批次 `feea54f9-5195-4bcc-9e2b-4e8be8835867` 下载并安装了 rc10，首次启动用时 182.513 秒。关闭融合后，W8A8 路径在 `aclnnDequantSwigluQuantV2` 收到零值 `clamp_limit`，触发 `EZ0026`。本次配置只在 A5 W8A8 上关闭专家并行，保留 TP8、逐层与 FAKE 路径。待真机核对引擎启动和写入回读，不能从离线参数检查推断已恢复。

### 2026-12-21　A5 首次加载与共享策略

- **现场进展**　A5 的 `script` 手动批次 `d7bf8576-c7d8-4150-8b82-72969542c128` 已下载并安装 rc10。八个 Worker 的 W8A8 权重均加载完成，首次启动在 MoE 算子 `WeightNZ` 报 `EZ1013`，耗时 222.526 秒。未执行写入或回读。详见[日志定位及重跑步骤](tc02-a5-trial.md)。
- **分支变更**　手动入口和新装站点默认共享。旧站点保留原策略。A5 手动试跑按空闲最少的卡计算预算，默认预留 8 GiB，首启和重启沿用同一参数。只在该环境的 W8A8 配置里关闭 GMM 融合，并核对两个阶段的实际命令。共享批次用于功能回归，正式验收和 RC 继续要求独占。
- **验证边界**　已用现场卡表回放并核对[手动入口 3b10055](https://github.com/xiaotangyuan528/inference-regression/blob/3b10055a62fcf4426fdb0a4660913ff9f0250737/deploy/daily/manual-tc02.sh)的启动参数。[环境隔离回归](../tests/test_trial_budget.py)和 A3 离线预览均确认 A2、A3 不继承 A5 融合开关。实际引擎能否通过初始化、写入与重启回读仍须在 A5 验证。镜像构建时的本地 DSH 自检不能代替这轮结果。

### 2026-12-21　统一部署入口

本次打包用同一个 Git bundle 生成安装器、升级包和[手动试跑入口](tc02-download.md)。手动入口在新目录运行，不再单独向 GitHub 拉取框架源码。该入口使用脚本模式，默认 rc13，可指定收录的候选版本。安装时也可明确固定同一版本，未固定时按站点选包。显式复跑可附加清单摘要。新装默认共享，已有站点沿用原策略。离线核对了版本、摘要、错误清单拦截和入口参数，未接入 A2、A5 真机。

### 2026-12-21　前版 A2 联调与独立分支

- **上版记录**　 [tc02-a2-20261221.2](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261221.2) 和 [新装、升级、手动触发步骤](tc02-download.md)。在隔离 Linux 中复核了安装器、升级包、离线包及 rc10 清单与 Wheel 的摘要。用模拟设备、容器和服务验证到 Docker 调用边界，未启动真实模型。A2 尚无 W8A8 八卡验收结果。
- **独立分支**　基于 `e809d82`，已集中维护启动参数、权重版本选择和时间预算，按用例和制品源隔离故障。手动、定时运行共用站点配置，A2 选 `script`。隔离 Linux 的 331 项 Python、17 项 Node 测试通过。另用临时 Docker 运行 16 项 CPU 容器测试，无 NPU 推理。DSH CLI 使用本机模拟模型，TC-02 记录 7 个决策，测试副本 TC-06 记录 10 个决策。用 `bash scripts/check-daily-offline.sh --dsh` 复核，详见[分支记录](daily-decoupling-review.md)。

## 02 每日构建守护总体架构

一个站点每批使用一种编排策略，按指派顺序串行执行。每组独立准备容器、输入、日志和报告。多个站点可以读取同一份指派表，各自选择匹配本机的任务。调度服务在本机启动，无需跨机控制权。

```mermaid
flowchart TB
    A["本机定时或手动触发"] --> B["任务指派<br/>选择站点、用例与策略"]
    B --> P["组装本批执行实例"]
    C["用例规格<br/>场景、题库、通过条件"] --> P
    E["环境规格<br/>模型、固定镜像与设备"] --> P
    P --> F["预检与保存计划<br/>按需下载候选，复查资源"]
    subgraph D["每组独立的 Docker 容器"]
        direction TB
        H["Script 按序选择<br/>或 DSH 根据状态决策"]
        G["运行核心<br/>校验动作和依赖"]
        I["安装与引擎启停<br/>推理与缓存读写"]
        G -->|状态与日志| H
        H -->|下一步| G
        G -->|批准动作| I
        I -->|结果与证据| G
    end
    F -->|就绪组| D
    D -->|执行结束| J["宿主机复核与归档<br/>检查证据及资源释放"]
    F -->|缺项组记录原因| J
    J --> K["汇总批次与通知"]
    J --> L["独立核对 RC 条件"]
```

**指派与运行的边界**　[任务指派](../tasks/daily/assignment.py)选择本机的运行范围和策略。[组装器](../scripts/daily/assembly.py)把用例、环境和本次显存预算绑定到批次中的独立实例。`summary.json` 的 `instances` 可定位每组计划摘要、制品类型和设备。`cases` 记录实际运行 ID、报告位置、资源释放和业务结果。`execution.json` 保留通知和发布前的执行记录。

### 手工运行和批次查询

已安装的 A2 在框架目录执行 `python3 daily.py check` 检查站点，`python3 daily.py run` 启动与定时器相同的服务。安装、更新默认不启动推理。更新器显式选择 `--run` 时，服务在本批次只解析一次候选版本，每组启动容器前复查设备。单独执行的预检与下一次实际运行各自选择当时的最新候选。

| 操作 | 命令或约束 |
|---|---|
| 查看本轮计划 | `python3 daily.py plan --case TC-02 --version 0.1.0rc13`。部署前可通过 `--config` 指定配置，未配置时预览 A2 示例。 |
| 单次复跑 | `python3 daily.py run --case TC-02 --version 0.1.0rc13`。仅查询该版本的清单和包，沿用站点策略。独占站点需要临时共享时另加 `--shared`。 |
| 本地候选 | `python3 daily.py run --case TC-02 --local /data/candidates/rc10 --manifest-sha256 <可信清单摘要>`。清单与同名制品放在该目录，制品也可放在其 dist 子目录。摘要可从站点可信配置读取。仍会检查源码、版本、内容摘要和包结构。 |
| 查看进度 | `python3 daily.py status`、`python3 daily.py logs --case TC-02 -f`、`python3 daily.py report`。默认选择最近的实际运行，跟随时固定批次。可指定 `--batch batch.XXXXXXXX` 查看预检或历史记录。 |

单次指定用例、版本、本地目录或共享卡时使用独立的只读联调入口，沿用相同的站点、执行器与判据，不更新正式候选记录，不发布 RC，不计入定时和故障恢复验收。默认上游查询失败保留原始失败原因，不回退到旧包。

**P0 离线证据**　2026-12-18，Linux x86_64 隔离环境下 `bash scripts/check-daily-offline.sh` 通过 254 项 Python 与 17 项 Node 测试。覆盖指定版本独占复跑、下载后资源变化、离线包篡改和报告定位。Script 和 DSH 的编排路径已核对，设备与外部模型未实跑。

### 场景、适配器与部署清单

- [场景编译](../tasks/daily/scenarios.py)支持步骤列表或有明确前驱的单链。仅接收注册过的动作，不从 YAML 读取命令。首批五组仍用写入、重启、回读。单独写入和同引擎外部回读适用于诊断，均不能替代 RC 所需的重启证据。
- [引擎适配器](../tasks/daily/engine_adapters.py)提供镜像依赖、内存参数和启动命令。[Connector 适配器](../tasks/daily/connector_adapters.py)声明制品、安装器、传输模式及必需读写证据。通用任务管理健康检查、启停和数据交接。通用断言、适配器最低要求及用例自定义断言必须同时通过。
- 环境按[引擎与模型规格](../environments/bindings.yaml)选择[共享调优配置](../environments/profiles/a2/profile.minimax-w8a8-tp8.yaml)。站点负责实际卡号、独占策略及镜像 ID。已安装站点的手动和定时入口都由批次按用例检查配置，一组有误时其他就绪组继续运行，整批保留未完成状态。
- 首次部署多组使用 `python3 install.py --site /绝对路径/nightly.json --check`。预检读取 v2 清单与各组已准备的固定镜像，再去掉 `--check` 进行部署。单组原有安装命令保持兼容。

**P1 离线证据**　Linux x86_64 下 260 项 Python 和 17 项 Node 回归通过。临时套件验证了新增 TC-06、分组隔离、单次启动与双次启动的显存核对、缩短场景阻断放行、多用例安装前检查。首次回归发现独立探测包缺少适配器依赖，已补齐并复测。没有启用另外四组，尚未在 A2 运行新增诊断场景。

### 制品来源、通知和验收

| 能力 | 单一职责与验证边界 |
|---|---|
| [候选选择](../scripts/daily/candidate_inputs.py) | 默认从 GitHub 获取最新提交对应的候选。可配置只读 HTTPS 制品站，或显式指定版本、本地目录进行联调。每批固定一次来源和摘要。单个仓库缺包、清单错误或缺少独立摘要，只阻断受影响的组。 |
| [执行归档](../scripts/daily/execution_archive.py) | 用例结束后先写入并读回 `execution.json`，将执行摘要记录到 `summary.json`。业务结果、归档、RC 和通知分别记录。关键归档失败会阻止放行，保留已取得的用例结论。 |
| [通知适配](../scripts/daily/notification_channels.py) | 策略决定是否发送，渠道负责凭据和传输。A2 关闭通知。可先用 `outbox` 检查本地消息，只有真实渠道确认并核对收件才算送达。正式运行不因缺通知凭据跳过用例。 |
| [调度取证](../scripts/daily/scheduler_evidence.py) | 手动与定时共用正式服务。通过定时器触发信息、服务调用 ID 和日志内的本批报告路径核对定时来源。单次联调和手动启动都不能冒充定时触发。 |
| [发布规则](../scripts/daily/promotion.py) | 统一校验正式范围、模式、资源独占和可信来源。复核全部必需用例的决策、业务断言和实际包。缩短流程、共享卡、临时 TLS 例外、指定版本和只读制品站均不发布 RC。 |
| [部署目录](../scripts/daily/site_layout.py) | 首次部署绑定代码和配置目录，按同一份模板生成并检查服务单元。工作目录、归档盘与模型路径由站点维护，已有 .7 环境可原地更新。 |

**P2 离线证据**　2026-12-18，隔离 Linux x86_64 下 275 项 Python、17 项 Node 和 16 项 Docker CPU 回归通过。DSH 0.2.2-rc.1 使用本地模拟网关和任务，TC-02 运行 `ac6dbe33-58c1-47ad-a3b0-f830ce371d7c` 有 7 次决策，临时 TC-06 运行 `30df7682-7e34-4de7-a61c-8466a71fb748` 有 10 次。实际下载的 rc10 Wheel 与提交 `701d2b63bb624e520b3d1e24c2e08695233bf56a` 一致，离线交接与二次校验通过，修改副本后复核拒绝。未在 A2 上加载本轮模型或进行外部通知。

### 模块分工与修改范围

| 变更需求 | 维护入口 | 运行时如何使用 |
|---|---|---|
| 换测试根目录、选套件、设置公共等待时间 | [每日配置](../config/nightly.yaml) | 默认 `test_root: testcases`、`suites: [kvclient]`、`environment: a2`。相对路径从仓库根目录解析，另可指定绝对路径 |
| 新增、移除、调整执行顺序 | [套件清单](../testcases/kvclient/suite.yaml) | 按目录发现用例。`enabled_cases` 依次指定启用项。未启用的用例不会占用设备 |
| 调整场景、模型、并行度、数据和通过标准 | [TC-02 配置](../testcases/kvclient/TC-02/case.yaml)与[用例说明](../testcases/kvclient/TC-02/README.md) | 公共[场景](../testcases/common/scenarios/cache_restart_readback.yaml)定义步骤和必查项。单组配置补充模式证据，也可使用独立题库和附加断言 |
| 更换机器或映射本地镜像、权重 | [环境模板](../environments/a2.yaml)、[镜像表](../environments/images.yaml)、[站点示例](../examples/nightly.json) | 环境提供资源默认值，站点提供本机镜像完整 ID、模型绝对路径、已分配卡号等。凭据留在宿主机受控配置中 |
| 切换策略或变更某一站点的任务 | [指派表](../config/examples/assignments.yaml)、[指派规则](../tasks/daily/assignment.py) | 指定 `environment` 和可选的 `station`，只让目标站点执行所选组合。本站已有显式 `mode` 时须与指派一致 |
| 新增执行能力 | [批次入口](../scripts/daily/nightly.py)、[计划解析](../tasks/daily/plans.py)、[任务分发](../tasks/daily/dispatch.py) | 解析受支持的步骤并生成实际 Workflow。新增引擎、Connector 或全新动作时补相应适配器和测试 |
| 变更发布策略 | [放行规则](../config/release.yaml)、[复核程序](../scripts/daily/promotion.py) | 单独核对必选范围、同一候选、DSH 决策和业务报告。修改测试清单不会自动降低放行要求 |

### 配置如何合成

1. **调度和机器分开配置。** [Nightly 定时器](../deploy/daily/kvclient-nightly.timer)启用后按北京时间每天 03:00 触发，旧版[候选定时器](../deploy/daily/kvclient-daily.timer)按主机本地时间 01:00 触发[同名服务](../deploy/daily/kvclient-daily.service)。服务读取 `/etc/ucm-daily/nightly.json` 覆盖仓库默认值。镜像别名依次从镜像表、环境、站点合并。权重路径依次取站点、环境的 `models[模型名]` 映射。无映射时在 `model_root` 下取用例的 `checkpoint.directory`，未指定时取模型名。正式预检要求本机镜像和权重均可用。
2. **业务配置逐层继承。** 套件提供场景、题库、后端和推理参数的默认值。单组可覆盖参数，通过 `minimum_deltas` 设指标下限或通过 `verify.py` 追加断言。场景和单组声明的内置检查项合并后须与适配器要求一致。设备数量由用例声明，宿主机只从分配给本任务的卡列表选择，按顺序取前 N 张并预检。
3. **运行前固定本轮输入。** 宿主机用 `batch.*/plans/<编号>/case.json` 保存解析后的步骤、问答和判据，记录 `planSha256`。可选的 `verify.py` 一起保存并校验摘要。容器只读挂载本组计划和候选，宿主机完成后按原计划核对。
4. **兼容旧站点。** 旧版含 `cases` 的站点仍保留原有用例选择和路径。切换到版本 2 时，先备份站点文件，迁移模型、镜像和资源映射，把执行范围写入套件，分别预览并核对差异。旧版站点不会自动改用新清单。

## 03 核心流程与正式用例接入

### 一轮如何运行

```mermaid
sequenceDiagram
    participant H as 宿主机
    participant C as 容器内运行核心
    participant D as DSH
    participant T as 任务与用例
    H->>H: 加批次锁，解析清单并保存计划
    H->>H: 逐组检查输入，缺项组记录配置位置并停止
    H->>H: 为就绪组固定上游提交，下载并校验候选
    loop 按清单逐组处理
        H->>C: 复查资源后启动固定镜像，挂载本组输入
        loop 逐步决策直到结束或阻断
            alt 本站使用 DSH
                C->>D: Workflow、状态、前序结果和日志
                D-->>C: 请求执行一个任务或结束
            else 本站使用 Script
                C->>C: 按 Workflow 顺序选取下一步
            end
            C->>C: 校验动作和前置条件
            opt 允许执行
                C->>T: 提交单个任务
                T-->>C: 退出码、业务报告和证据
            end
        end
        C-->>H: 本组结果、决策与运行 ID
        H->>H: 复核、清理和归档
    end
    H->>H: 汇总批次，核对发布条件并通知
```

1. **检查输入并选包。** [资源检查](../scripts/daily/preflight.py)按启用清单检查模型、镜像、卡、驱动、端口和报告盘，故障组记录所需配置文件和字段。[候选处理](../scripts/daily/delivery.py)按就绪组确定需要的制品。UCM 使用带 KV Client 的 Wheel，Mooncake 使用独立插件。每种候选在本批只下载一次，核对上游提交、清单与 SHA-256。绿区只读下载，缺少匹配包时记录未完成，保留其他可运行组。
2. **逐组执行。** [矩阵执行器](../scripts/daily/matrix.py)按本站最终策略调用 `scripts/run-a2-docker-daily.sh`，容器执行 [run-daily.sh](../scripts/run-daily.sh)。脚本按任务图顺序运行，选择 dsh 时由 [DSH 入口](../scripts/daily/run-dsh.mjs)驱动运行核心逐次请求动作。TC-02 的依赖顺序为 `download → install → start → write → restart → readback`。其中 `download` 从只读目录取包并再次校验。六步成功后还需完成结束决策。
3. **异常隔离。** 名称重复、清单为空或全局配置错误会阻断批次。单条用例配置错误、单仓缺包、单组启动失败只影响相关组。DSH 连接或决策异常记未完成，保留日志，禁止自动切换成脚本继续。
4. **复核。** 宿主机[核对证据](../scripts/daily/evidence.py)，包括 `case.json`、`workflow.json`、实际镜像 ID、包摘要、`decision-*.json`、步骤执行结果和业务报告。`batch.*/summary.json` 记录启用项、未启用项、缺少的发布必选组和每组报告位置。业务结果、通知回执和实际收件分别核对。

### TC-02 如何判断通过

TC-02 使用 MiniMax-M2.7 W8A8-QuaRot、8 卡 TP8 和专家并行，覆盖 vLLM-Ascend → UCM → KV Client → FAKE 的逐层读写。模型推理使用实际权重，FAKE 只承担存储后端。下面是正式用例要求，运行进展见第 04 节。

| 检查点 | 执行动作 | 必须取得的结果 |
|---|---|---|
| 版本与启动 | 校验候选，安装 Wheel，启动服务 | 包来源与摘要相符，选定镜像、模型、设备和缓存方式正确，服务可接收请求 |
| 首次写入 | 提交[固定材料和问题](../testcases/common/datasets/workshop.json)，记录请求前后指标 | 最终回答匹配参考答案之一，观察到 KV Client 写入、逐层保存及本轮产生的 FAKE 文件 |
| 重启回读 | 保留本轮 FAKE 数据，重启引擎，重放相同请求 | 再次独立判定回答，要求外部命中、KV Client 加载、逐层等待完成并实际读取本轮写入的对象 |
| 结论与归档 | 核对两阶段 `test-report.json`、`observations.json` 和 `io.json` | 无相关缓存错误，必查项全部通过。能从批次追溯到版本、运行 ID、动作和请求 |

[答案检查](../tasks/daily/case_probe.py)剔除思考段并规范化最终回答。当前题目问研讨会地点，`Shanghai` 和 `上海` 均可接受。两次回答可以不同，含有目标词的否定句不通过。回答正确仍须证明命中并读取外部数据。业务断言不通过记 `failed`，执行异常或必需证据缺失记 `incomplete`。

### 增删用例需要改哪里

1. **添加。** 在 `testcases/kvclient/` 下复制相近用例，新目录名与 `case.yaml` 的 `id` 一致。按需修改步骤、模型、资源需求和检查项，更新同目录 `README.md`。新目录先保留在清单之外。
2. **扩展。** 已支持的动作可在 `testcases/common/scenarios/` 组合。需要独立试题时使用 `data.json`。需要额外断言时提供经过评审的 `verify.py`，由独立任务接收各动作的 JSON 证据并输出布尔值。附加断言只能收紧条件。详见[接入步骤和示例](../testcases/README.md)。
3. **启停。** 在独立验证副本里启用新组。通过后加入套件的 `enabled_cases`。有独立指派时，修改本站的 `cases` 或站点 `enabled_cases`。停用只改对应清单，永久移除前核对所有站点和独立放行规则。使用新算力设备、全新动作或未适配的引擎时，需补充环境或执行能力。

在 Linux 仓库根目录依次预览通用套件、A2 正式模板和已部署站点。预览只读取配置，不联网、不分配设备、不发通知。

```bash
python3 scripts/daily/nightly.py --plan
python3 daily.py plan --config config/a2-site.json
python3 scripts/daily/nightly.py /etc/ucm-daily/nightly.json --plan
```

核对 `enabledCases`、`executionPolicy`、`cases`、`errors` 和 `missingReleaseCases`。通用套件默认 TC-02，缺少 TC-01、TC-05。A2 正式四组按 `assigned` 执行，仍缺少 [Wheel 放行必测组](../config/release.yaml) TC-05。`--all` 预览不会更改每日清单。若计划符合预期，再按[部署步骤](nightly.md)在目标机器预检。

### 每日结论和 RC 放行

- **每日结果**覆盖本批全部启用组。单独运行 TC-02 时，结果仅覆盖这一组。[RC 复核](../scripts/daily/promotion.py)按顺序返回首个不适用原因，依次检查共享卡、指定版本联调、只读来源、下载证书例外、编排模式和必测范围。前置检查通过时，A2 的 `script` 对应 `mode-policy`。只有前五项都符合且缺少必测组时才返回 `partial-scope`。
- **UCM RC** 要求 TC-01、TC-02、TC-05 使用同一份 Wheel 并通过复核。Mooncake 独立插件组失败会影响每日结论，UCM Wheel 的放行按自身三组证据判定。增删用例时保持放行规则独立，防止意外放宽条件。
- **发布操作**按现有策略在周五检查。绿区关闭自动出包和发布写入。后续启用前需在授权环境演练。部署包的 GitHub 预发布页仅用于传递框架和工具，与待测 Wheel 的 RC 判定相互独立。

## 04 阶段性验证与能力边界

### 2026-12-30　四项异常处理复验

- `d4c0350`、`172ad97` 沿用同一套 Script 和 DSH 入口。最新批次目录已创建但摘要缺失或损坏时，默认查询报出该批次并退出。历史记录仍可用 `--batch` 查。若当天没有创建目录，默认值仍是最近实际批次，需核对业务日和触发来源。
- `--verify` 复核执行证据。加 `--service` 后，同一次服务调用要有匹配的批次路径和唯一终态日志，整数退出码、通知策略及交付时间也要一致。交付未完成时，状态页保留用例结论并显示“服务未确认”。
- 本批容器残留或移除未确认时，下一组在启动前按运行标签复查重叠卡。容器仍在或查询失败就阻断该组，确认已移除后允许后续组继续，保留原失败。定时调用标识或时间无效时，在取包前退出。用宿主机启动时间减去触发时间，要求差值在 `[0, 300)` 秒内，兼容北京时间补偿。
- A2 共享卡、FAKE 离线复验采用 `172ad97`，20 个场景均符合预期。Script 批次 `batch.wwvx3zjy` 和 DSH 批次 `batch.s9lb_6tr` 各通过 39 项断言。跨日摘要 `batch.hx6mzhla`、交付未完成 `batch.urx324id`、容器残留 `batch.a6ykhtb_` 和过期触发 `batch.w4yo6x20` 均按预期拦截。Leader 最终独立复验 14 批。补齐测试数据后，`59dfa69` 的 `bash scripts/check-daily-offline.sh --dsh` 通过 711 项 Python、17 项 Node 测试和两种编排回环。时钟、服务日志、制品源、推理和设备均为模拟，真机验证仍待 A2 到位。

### 2026-12-30　A2 四组默认计划与升级保护

- `7bbea5f` 将四组指派放在 [A2 站点模板](../config/a2-site.json)。[旧试跑](../config/trials/a2-modelslim.json)和正式模板共用环境绑定，试跑权限不变。[单镜像模板](../config/single-image-site.json)、通用套件、AISBench 联合配置、A5 及 RC 策略保留原范围。
- 定时与手动入口经 `scripts/daily/nightly.py`、`scripts/run-a2-docker-daily.sh`、`scripts/run-daily.sh` 进入任务。Script 串行，DSH 逐步决策。首次安装及两个定时入口核对各组资源，正式执行时仍按用例和制品隔离失败。
- 旧站点普通升级不扩组。显式应用站点清单需检查实际启用范围和功能开关。自定义安装目录可保留未使用且内容未变的示例文件。升级器拒绝外部 Master 冲突、已改写的示例和链接文件。已指定 Nightly 的站点拒绝冲突的 `--follow-latest`。旧单组和试跑归档使用新版复核，结果不变。
- [离线复核](a2-model-feasibility.md#离线联验)覆盖 15 个流水线场景和 42 个安装及定时检查。Python 704 项、Node 17 项、Docker 专项 16 项及本地 DSH 回环通过。独立工作区复验正式四组、两种升级入口和历史归档。生产 systemd、真实 A2 设备、实际权重与镜像仍需现场验收。

### 2026-12-29　A2 配置与权重核对

- [试跑配置](../config/trials/a2-modelslim.json)按[环境绑定](../environments/a2.yaml)为现有模型挑选权重格式和运行参数。TC-03 采用 TP4、EP 和逐层范围传输。其余三组采用八卡。该版本的 A2 清单只启用 TC-02。
- 试跑入口保留 Script 工作流、功能断言和归档复核。新配置禁止安装为正式站点，不能参与补包、通知和发布。硬件、镜像与模型限制见[权重核对记录](a2-model-feasibility.md)。

### 2026-12-22　组装与验收回归

- A2、A3、A5 分别用 Script、DSH 离线预览 TC-02，得到同一份业务定义和三份部署摘要。共享显存按原始设备观测重算，仍禁止正式放行。独立手动脚本选择 TC-02，站点指派和套件清单保持不变。
- [报告校验](../scripts/daily/report_checks.py)由单组收尾、批次验收和 RC 复核共用。两次重启回读的第二份证据能独立归档。缺题、缺步骤、替换写入对象或删除新版报告的步骤标识均无法通过。旧单题摘要仍可按原协议读取。
- Linux x86_64 使用 Python 3.12.16、Node.js 24.24.0，416 项 Python、17 项 Node 和 16 项真实 Docker CPU 回归通过，覆盖超时、互斥和恢复。DSH 使用本地模拟网关，TC-02 有 7 次决策，临时扩展组 TC-06 有 12 次决策。安装、升级及手动入口演练使用替身检查到 Docker 启动边界。各项均未加载模型，也未触发正式发布或外部通知。

| 离线编排证据 | 运行 ID | 验证范围 |
|---|---|---|
| TC-02 · DSH | `1fd34ebc-dd56-4155-b0eb-40ec7f37be3d` | 候选下载至回读的六个动作及结束决策 |
| 临时 TC-06 · Script | `f9cef59b-ae53-44a2-a0d9-d41d801ca012` | 无模型网关，11 个动作顺序执行 |
| 临时 TC-06 · DSH | `c9219ffc-4e57-4ce5-a290-b19ba42866e4` | 两次重启与回读、附加验收、结束决策 |

复现入口见[五项复核](daily-decoupling-review.md#本轮五项复核)。临时用例由测试脚本在临时目录生成，未加入每日清单。

### A5 手动联调 · 2026-12-21

[TC-02 现场问题与缺陷记录](tc02-a5-trial.md)列出现场现象、处理、回归与剩余风险。使用 [A5 资源配置](../environments/a5.yaml) 和同一份 TC-02，保留 W8A8、TP8、逐层写入和重启回读判据。现场完成安装和模型权重加载，遇到融合算子配置错误。当前为脚本联调，尚无完整的 A5 业务通过结论。

| 问题 | 结论 |
|---|---|
| 950PR 八卡全部报健康或 HBM 信息缺失 | 确认是设备表解析缺陷。已支持分列型号和无 Chip 的进程行，现场复测可读取每卡剩余 HBM |
| 第二次预检要求 111,412 MB，最低剩余 76,658 MB | 原 85% 预算触发保护。现场改用固定 50% 后八卡均加载完权重。新入口按当时的卡表回放计算为每卡 66 GiB，另预留 8 GiB |
| `WeightNZ` 动态配置缺失 | 脚本批次 `d7bf8576` 首启报 `EZ1013`，尚未执行缓存写入。仅 A5 对应的资源配置关闭融合。A3 编译清单包含该算子，仍须用匹配镜像实跑 |
| 证书、静默下载和共享入口 | 单独记录信任链与操作问题。临时例外和共享模式不改变正式站点策略 |

### TC-02 切换 W8A8 主模型 · 2026-12-21

[8 卡部署包 tc02-a2-20261221.2](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261221.2)使用[框架提交 b889395](https://github.com/xiaotangyuan528/inference-regression/commit/b88939560dd67ac82763171cf78d7171daf58d1a)。现有站点使用 `update-tc02.pyz`，新装使用 `install.py`。附件摘要见 [SHA256SUMS](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261221.2/SHA256SUMS)。

- [用例配置](../testcases/kvclient/TC-02/case.yaml)保留服务名 MiniMax-M2.7，权重默认目录为 `/data/models/MiniMax-M2.7-w8a8-QuaRot`。可用站点 `models["MiniMax-M2.7"]` 指定实际位置。原 FP8 预检只能作为历史证据。
- [升级入口](tc02-download.md)先核对 W8A8 量化描述、模型层数、分词器和权重分片。启动与重启均使用 TP8、专家并行和 `--quantization ascend`。不启用 EAGLE、四卡或自动降卡。写入、重启回读和参考答案判据保持不变。
- 定时器和手动正式入口共用站点配置。单次指定版本只用于联调。A2 仍采用 script 和固定 Docker 镜像，DSH 使用同一份任务计划并逐步决策。实机加载、逐层写入和回读结果待 A2 验证。
- 在隔离 Linux 环境运行 `bash scripts/check-daily-offline.sh --dsh`，291 项 Python 测试和 17 项 Node 测试通过。[新增回归](../tests/test_minimax_w8a8.py)覆盖选卡数量、错误权重拦截、升级预览和两次启动参数。真实 DSH 配合本地模拟网关和任务完成 TC-02 的 7 次决策与扩展用例的 10 次决策。

隔离 Linux 演练覆盖全新安装、从 20261218.7 和 20261221.1 升级、重复升级，以及安装器和站点目录两处复检。错误目录或旧 FP8 权重在切换前被拦截。手动指定 Wheel 0.1.0rc10 的脚本入口核对到 Docker 启动参数。演练采用真实候选包、发布的量化描述和分片索引，模拟权重内容、服务管理和设备，不计入 A2 业务验收。

### TC-02 启动失败与恢复 · 2026-12-18

| 位置 | 观测与处理 | 结论 |
|---|---|---|
| A2 实机，Docker，script | 运行 `bc531637-d52f-4e67-aa59-044f9b1ff24a` 使用 rc7。下载和安装成功，FP8 权重加载耗时约 25 分钟。显存比例 0.80 时，`output/write-engine.log` 报告 KV 缓存剩余 −1.48 GiB，随后无法分配缓存块 | 停在首次启动，未执行写入或回读，已手动停止 |
| 用例配置 | [TC-02 A2 参数](../environments/profiles/a2/profile.minimax-w8a8-tp8.yaml)为两次启动指定显存比例 0.85，每卡要求至少 58,000 MB 空闲。站点显式设置比例时优先，空闲下限取更严格的值。验收检查两次实际参数 | 分支新装默认共享 8 卡，正式验收须显式切换独占。实际 KV 容量仍需在 A2 复测 |
| Linux 隔离 Docker，script | [启动状态检查](../tasks/daily/engine_health.py)在模型服务父进程存活时识别模拟的 −1.48 GiB 和分配失败。运行 `ef26a4b2-5dd9-4fcd-aa76-b2944dced14f` 的启动步骤约 4 秒返回未完成，后续步骤跳过。保留旧锁文件复跑 `1c52c98d-13b5-4be5-a594-5088ebb579ba`，6 个步骤通过 | 验证失败处理、隔离和下一轮恢复。NPU、模型、候选包及缓存读写为模拟数据 |
| 正式入口 | 手动和定时均进入同一服务，按站点 `mode` 走 Docker。脚本按任务顺序执行，不访问模型网关。手动运行可观察当前步骤、耗时及分片进度 | 下载、安装、启动、写入、重启、回读。定时触发和 A2 缓存断言待现场验证 |

[控制器锁](../scripts/run-daily.sh)按本轮报告目录隔离。宿主机卡锁及容器内卡组锁使用 `flock`，描述符关闭后自动释放。[锁回归测试](../tests/test_daily_host.py)保留历史锁文件并确认真实持锁时重复启动被拒。异常清理只处理本轮标签匹配的容器，随后检查容器及卡的释放情况。站点日志和失败证据保留，不手动删除锁。

### A2 安装、手动触发与离线证据 · 2026-12-21

[上一版预发布](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261221.1)对应[框架提交 394c645](https://github.com/xiaotangyuan528/inference-regression/commit/394c6457458236bd5652c2976ac1de97b468cd2e)。[操作指南](tc02-download.md)分别给出新装、更新与复跑命令。新装和更新均不自动启用定时器。

| 检查 | 结果与边界 |
|---|---|
| 安装与升级 | 在临时 Linux 环境执行真实部署包和 .7 到本版的 Git 更新，验证重复更新、拒绝覆盖本地修改、保留模型和镜像。新装批次 `batch.jx_w8gw1` 完成预检，未启动推理。模拟 ARM64 主机、设备、镜像及系统服务。 |
| 手动与多组试跑 | 实际读取 rc10 和插件 rc3 的清单及文件。默认手动批次 `batch.bqo2omdl` 经模拟服务调起 TC-02，在 Docker 启动命令处注入失败，按预期返回 incomplete。另四组分别验证到同一边界。只有 TC-02 配好资源时，其余四组独立报告缺项。补齐模拟资源后五组预检通过，定时清单仍只有 TC-02。 |
| 离线回归 | Python 3.12 下 285 项、Node.js 24 下 17 项及实际 Docker CPU 测试 16 项通过。DSH 通过本地模拟网关对 TC-02 作出 7 次决策（`e85074b2-dd2c-4fb5-923b-5bdc48d7dd5e`），对扩展组作出 10 次决策（`d13da262-6a07-48c2-9136-ce2a84d20fd0`）。本轮没有调用 A2、外部模型网关或真实通知服务。 |
| A2 现场顺序 | 先用 `python3 daily.py run` 验证默认服务，核对两次引擎启动、答案、逐层读写、外部命中、加载证据、报告和清理。再检查定时触发与通知。其余组单独验证通过后，逐条加入 `enabled_cases`。 |

### 单组运行与五组预检 · 2026-12-21

- `install.py` 完成首次部署及预检。站点 `mode` 决定脚本或 DSH 编排。正常手动入口 `python3 daily.py run` 和定时器调用同一 systemd 服务，经 nightly、用例清单、固定 Docker 和任务定义执行。A2 按 script 顺序运行，关闭通知。DSH 的决策验证单独保留。
- [用例接入](../testcases/README.md)分为离线预览、主机预检、单组试跑和启用四步。`plan --all` 与 `check --all` 读取完整目录，另报真实计划 `scheduledCases`。本地 Master 可按需从 TC-03 或 TC-04 取镜像与端口，沿用预检的配置，不改变已启用清单。
- [接入回归](../tests/test_case_rollout.py)只修改外部用例目录的 `enabled_cases`，按顺序从 1 组扩展至 5 组。模拟 TC-04 依赖缺失时其余 4 组仍能预检。接入前需准备模型与对应固定镜像，Mooncake 两组还需匹配的 Store 和可达的 Master。上述结果只覆盖框架接入，五组在 A2 上的完整验收仍需现场证据。

### 同源候选核对 · 2026-12-21

两仓均对应 [UCM develop b186cf5](https://github.com/ModelEngine-Group/unified-cache-management/commit/b186cf59affa2c137d5c932995b20eced439627b)。已分别下载、校验清单和包，并运行 `delivery.py --both --verify`，两仓返回 ready。

- [UCM Wheel 0.1.0rc10](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc10) 的 Fork 标签未触发构建，本次用[独立 ARM64 构建](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50712844954)补齐。下次代码变化仍需核实自动出包，缺包时不可沿用旧包。
- [Mooncake 插件 0.1.0rc3](https://github.com/xiaotangyuan528/Mooncake/releases/tag/kvclient-mooncake-0.1.0rc3) 由 [Fork 流水线](https://github.com/xiaotangyuan528/Mooncake/actions/runs/50711954382)生成，镜像内 Store 需匹配接口提交 `80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c`。
- [部署说明](tc02-download.md)区分本次部署包的校验与站点的候选下载。仅公开下载可选择临时证书例外，同时要求独立可信清单摘要。使用例外时不可发布 RC。长期每日跟踪新版本需恢复可信 CA。

### 候选包交接 · 2026-12-18

两仓均使用 [UCM 官方 develop 的同一提交](https://github.com/ModelEngine-Group/unified-cache-management/commit/701d2b63bb624e520b3d1e24c2e08695233bf56a)。工作站通过只读选包入口再次下载两份候选，清单版本、源码提交及文件摘要核对通过。A2 仍只启动 TC-02，不下载 Mooncake 插件。

- [UCM Wheel 0.1.0rc9](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc9) 使用 [Fork 构建文件](https://github.com/xiaotangyuan528/unified-cache-management/tree/bacdd5aafde71102e9b1bb5c8ac5dac985d7ee30/.github/kvclient)。rc8、rc9 标签推送后未观察到原流水线触发，本轮通过[独立 ARM64 验证任务](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50245131295)构建。核对产物后上传至已有 rc9 标签的候选页。该结果不证明 UCM 标签自动出包已恢复。
- [Mooncake 插件 0.1.0rc2](https://github.com/xiaotangyuan528/Mooncake/releases/tag/kvclient-mooncake-0.1.0rc2) 由[插件仓工作流](https://github.com/xiaotangyuan528/Mooncake/actions/runs/50242151311)生成。接口版本为 `80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c`。两份产物均为候选，未执行周级放行。
- 出包工作站可执行 `python3 scripts/daily/delivery.py --config examples/nightly.json --both --verify` 做只读核对。仅在已授权的出包环境使用 `--build` 补齐缺包。A2 站点配置保持 `UCM_AUTO_BUILD=0`、`UCM_RC_PUBLISH=0`。

### A2 .8 安装与升级演练 · 2026-12-18

- [部署包与校验清单](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261218.8)使用[框架 8367a68](https://github.com/xiaotangyuan528/inference-regression/commit/8367a68f33de04725dd403ebd71d1fc750fea6ee)。已有 .7 站点下载 [update-tc02.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261218.8/update-tc02.pyz)，SHA-256 为 `b20ac41cc84fc8226c8b115ed250ce6cd9d60188d61c2f622f710a038732597b`。首次部署的完整包 SHA-256 为 `b14e4dc4793bea5199f0f5b07fb21767433a2f418b0de1289ad3a0f5060f8ef3`。
- Linux 隔离环境使用版本包内的实际代码和 Git 历史演练 .7 升 .8。更新前检查本机改动，重复执行保留站点配置、模型、镜像和服务单元。另验证自定义安装目录及服务路径、手动入口与指定版本入口。演练模拟了 ARM64 识别和 systemd，未在 A2 上启动定时器或外部通知。
- 当时的 A2 版本使用 `script`，只启用 TC-02，通知关闭。正常手动运行 `python3 daily.py run` 经过同一定时服务。限流时可用 `python3 daily.py run --case TC-02 --version 0.1.0rc9` 单独验证已核对的候选，保留独占 8 卡要求。这次指定版本的结果只供联调，不计入每日验收或 RC 放行。执行详情见[部署指南](nightly.md)。

### A2 .7 部署验证 · 2026-12-18

- [更新包](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261218.7/update-tc02.pyz)和完整包绑定[框架 68e8d2b](https://github.com/xiaotangyuan528/inference-regression/commit/68e8d2bba8a3d98b3b9eceaf863f954c17811069)。更新文件 SHA-256 为 `976babeced22f99164edce15da87878b0950ef1a72acd93bd79bfbeafc0b9a23`，完整包 SHA-256 为 `25016866e657381c8d9d5d04fab57bb5fa269bc27d0e1d200098cc6a097d84cc`。
- Linux Python 3.9.9 与 3.12 各通过同一套 249 项 Python 测试。模拟站点使用实际打包文件验证了首次安装、预检失败后修正模型路径、.5 和 .6 升级、同版复检和转交正式服务。升级前后核对了模型及镜像配置、服务单元、定时器和 YAML 依赖的摘要。系统服务、网络和设备为模拟，未修改 A2。
- 重新跑隔离 Docker 失败恢复演练。首次启动失败运行 `3d067667-bf65-4402-b255-0052540b1175`，耗时 4.091 秒，报告定位到缓存块分配失败。下一轮 `076a01d6-5455-46e6-97d5-bee9127c9b41` 复用同一测试环境，六步通过。两轮均观测到容器及模拟设备已释放。实际 A2 上请先核对两次启动的 KV 空间、逐层写入、外部命中与回读结果。

### A2 .7 发布文件回读 · 2026-12-18

- 从 [A2 部署预发布页](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261218.7)匿名下载全部 6 个文件并核对 SHA-256。[安装器 3fd3c6b](https://github.com/xiaotangyuan528/inference-regression/commit/3fd3c6bff29fd33c99cdf0fdf9d38276d1ebd475)在线下载及离线校验均通过。使用回读文件在 Python 3.9.9 隔离环境复跑了首次安装、.5 和 .6 更新及同版重入，服务、设备和网络为模拟，未开启定时器。
- 工作站以公开下载例外和随包清单摘要 `b39e17d89184ad0fe65be03cce8a9a4e641d58aff2a2afc438fc458c0c44981e` 实际选中 rc9 并核对 Wheel。使用错误摘要复测，在启动容器前阻断。共享卡脚本演练在保留旧锁时通过。正式入口仍以独占 8 卡的 TC-02 为准，现场通知关闭。
- 后续在 A2 宿主机从 [更新说明](tc02-download.md#更新已有站点)进入同一正式服务。以该机 `BATCH_REPORT` 指向的报告确认业务结果和资源回收。若上游提交或清单已变化，按新候选复核，禁止沿用旧摘要强行启动。

### 框架回归与历史实机结果

历史部署包见 [tc02-a2-20261218.8](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261218.8)。离线环境为 Linux x86_64、Python 3.12、Node.js 24、Docker 和 DSH。使用真实 Docker 和 DSH 程序，模型网关由本地模拟服务响应。设备、候选包、业务推理、缓存观测和通知由测试数据模拟。

| 验证项 | 证据 | 可得结论 |
|---|---|---|
| [离线回归](../scripts/check-daily-offline.sh) | 249 项 Python、17 项 Node.js、16 项 Docker 测试全部通过 | 覆盖配置解析、隔离、动作校验、报告复核和放行规则 |
| [用例扩展](../tests/test_case_suites.py) | 临时复制为 TC-06，清单按 TC-06、TC-02 排序，预览和 Python 回归通过 | 沿用已有执行能力时可只改测试目录。临时用例没有加入正式清单 |
| [DSH 逐步决策](../tests/dsh_loopback.py) | TC-02 运行 `f9915e4c-e67b-4d3e-8ea8-98f6e4bf8330` 有 7 次决策。临时扩展组 `d77b9086-2fd2-452b-895c-85f38173f3d5` 增加两次健康检查和自定义验收，共 10 次决策 | DSH 可根据不同步骤清单逐次选择任务并结束。已离线联跑两组，未连接真实模型网关 |
| 既往 A2 单卡 Docker 验证 | 脚本模式 `9905df01-05a6-472d-b50a-01fc9b68faab` 完成写入和重启回读，宿主机通知超时 | 仅证明当时的单卡场景 |
| TC-02 既往 A2 进展 | `ab85cf3a-a54b-4b3b-9e34-528c7bdb6a15` 下载、安装通过，服务启动未通过。FP8 单独推理预检随后通过 | 尚缺固定成品镜像下脚本模式、8 卡、真实逐层读写、定时触发及通知送达的完整证据。DSH 单独验证 |

另四组仍需目标机分别验证。首批只覆盖 KV Client＋FAKE，真实 ASU 盘框与正式版本评测单独安排。既往候选构建与下载证据保存在[历史记录](daily-evidence-history.md)。

### A2 部署包交付复核（2026-12-17）

[tc02-a2-20261217.2](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261217.2) 固定在 [cf44209](https://github.com/xiaotangyuan528/inference-regression/commit/cf442094e17f4820e5e64265d1292e122316df43)。保留旧版以便回退。本次交付验证不需要在绿区配置 GitHub 写入凭据。

- **取包。** [部署包](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.2/tc02-a2.tar)共 236,431,360 字节，[SHA-256](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.2/tc02-a2.tar.sha256) 为 `2a7f811359bf457ba9714e3753428f5c2420e46ea7a1d23e75ff2d52a21a9858`。未登录状态下完整回读，摘要一致。工作站单连接下载过慢，已停止该次下载。使用[本版分段下载工具](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.2/download-tc02-parts.py)执行 `python3 download-tc02-parts.py` 已成功取包并校验。该附件只传输文件，不参与定时运行。
- **还原。** 9 个内部文件通过校验。从包内 Git bundle 独立克隆，提交和分支一致，Git 完整性检查通过。在未预装 PyYAML 的隔离环境中使用包内解析器，预览发现 5 组，只启用 TC-02。
- **复测。** 还原后再次通过 198 项离线测试。Linux 本地 DSH 运行 `83e8060e-19ff-4526-8a4b-bf8fe49b2dbe` 和 `d4bc5ba5-3a78-42de-afd6-ae28efe32d38` 分别完成 7 和 10 次决策。补充的 Docker＋DSH 双组模拟联跑通过。模拟边界同上，A2 正式运行状态保持待验收。

### 首次部署入口（2026-12-17）

- [install.py](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.2/install.py) 是可单独下载的 Python 入口，[源码与测试](https://github.com/xiaotangyuan528/inference-regression/commit/2dea9f84d560908b4fb937b82c7fccf0e9acc918)独立于部署包。A2 首次运行 `python3 install.py`，自动取得并校验上面的固定包，调用原有安装器完成镜像、站点、系统服务和预检。跨区可先执行 `--download-only`，在 A2 复用同一命令。操作见[首次部署](tc02-download.md#1-a2-首次部署)。
- 入口保持原有执行边界。安装不会启用定时器或发送通知。正式执行仍由 `kvclient-daily.service → nightly.py → matrix.py → run-a2-docker-daily.sh dsh` 进入固定镜像，由 DSH 逐步决策。安装提示 `CHECK_RESULT=ready` 只表示预检通过。
- 该分支新增 [11 项安装回归](../tests/test_first_install.py)。合计 176 项 Python、17 项 Node.js、16 项 Docker 测试通过。DSH 离线验证 TC-02 运行 ID 为 `fd7dbdeb-1630-4241-96eb-65a5a3a990cb`，临时扩展组为 `28822e8f-2038-4a83-98cd-f987421cc295`。隔离 Linux 环境用真实 Git bundle 和交互终端演练首次安装及同版复检，配置未变，未重复构建。安装演练中的 ARM64 设备、Docker 构建、systemd 和候选服务均为模拟，A2 正式验收进度未改变。

### 2026-12-17 · 模型迁移与安装前检查

- 首次安装在临时目录加载已校验的框架，默认从 `/data/models` 下定位 MiniMax-M2.7 FP8。显式配置始终优先。模型移动后只需修改站点的 `models["MiniMax-M2.7"]`。操作见[主机检查与修改位置](tc02-download.md#主机检查与修改位置)。
- 已部署站点和定时任务使用[同一套本机检查](../scripts/daily/host_paths.py)。只检查已启用用例实际需要的资源。先检查再选包，每组运行前复检。诊断结果写入 `summary.json`，缺项组不进入 DSH 业务流程。独立预检还检查网络入口，不发送模型或通知请求。
- [主机检查回归](../tests/test_site_preflight.py)覆盖旧地址、平铺目录、分片和分词器缺失、配置冲突、异常隔离及凭据保护。隔离 Linux 环境通过 198 项 Python、17 项 Node.js、16 项 Docker 测试。DSH 离线回环记录为 TC-02 `1e94fdc7-c98c-45c9-89da-5cdbeddc4054` 和临时扩展组 `50110951-455e-47df-aa3d-bb4b69767989`。真实 Docker 与 DSH 客户端的模拟批次通过，NPU、候选、模型和外部服务均为测试替身。A2 的实际目录、模型加载和定时执行尚未现场验收。

- [部署包 tc02-a2-20261217.3](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261217.3) 使用框架 [ed63b06](https://github.com/xiaotangyuan528/inference-regression/commit/ed63b0678893167498275790e04b056858b6bc78)，独立安装器固定部署包 SHA-256。隔离环境用该包演练了首次检查、首次安装、同版复检、模型移走后阻断、修改站点路径后恢复。演练使用真实离线包和 Git，模拟主机设备、Docker 构建、systemd 与外部服务。原 .2 版保留用于回退。

- [安装器 062c1a9](https://github.com/xiaotangyuan528/inference-regression/commit/062c1a96efcc93e3c54c6501edafb0cdd16f79f3) 已从公开 Release 回读。使用未登录的下载端执行 `--download-only`，再从生成的转移目录执行 `--verify-only`，两次均核对通过。包大小 236,472,320 字节，[SHA-256](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.3/tc02-a2.tar.sha256) 为 `09222bd28609894fe4e1d32b82a6819ddf0b146b73eadb3db283cae8086b7d3f`。两种目录布局均完成模拟安装前检查，包括权重直接存放在 `/data/models` 的情况。

### 站点编排与验收解耦 · 2026-12-17

- A2 发行包默认使用脚本。手动和定时入口读取同一份 `/etc/ucm-daily/nightly.json`，通过顶层 `mode` 选择策略。用例、镜像和候选包不随编排策略改变。镜像制作时的 DSH 断网自检无需访问模型网关。
- [运行证据](../scripts/daily/evidence.py)按控制器复核动作记录。[用例复核](../scripts/daily/case_evidence.py)检查计划、实际制品、业务断言和任务完成状态。通知读取统一批次结果，验收对照启用清单、设备和两轮收件证据。异常演练独立注入，任何模式均在取包和启动推理前停止。
- [候选来源](../config/sources.json)管理上游分支、两个 Fork 的工作流和标签。RC 范围和允许模式单独放在 [发布配置](../config/release.yaml)。当前脚本测试不触发周级发布。
- 隔离 Linux 中验证了两种编排策略，使用真实 Docker、模拟硬件和推理。绿区 A2 的 TC-02 运行、重启回读与实际通知仍需现场验证。

### 2026-12-17 · A2 宿主机 Python 3.9.9

- [上一版 .4](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261217.4) 的 240 项离线测试和公开下载校验已通过，但安装程序要求宿主机 Python 3.10 及以上。3.9.9 主机请使用 [新版安装说明](tc02-download.md)。
- 宿主机安装、配置和任务验收支持 Python 3.9，固定镜像内仍使用 CPython 3.12 安装 ARM64 Wheel。核对动作前检查 Workflow 长度，再逐项校验顺序和内容。下载错误即使没有响应体也保留原始状态和重试判断。
- 隔离 Linux 下，Python 3.9.9 通过 209 项 Python 测试。脚本模式使用真实 Docker 和容器内 Python 3.12 演练了 TC-02（`b08775d1-c5b1-4144-86b6-042942b4eb55`）及临时 TC-06（`ca9f67ef-2ed1-4e46-ac04-5efc8c90a641`）。演练模拟设备、候选、网络与推理，无法证明 A2 上的模型、缓存或通知已经通过。

### 版本交付与首次部署核对 · 2026-12-17

- [安装器 366bf56](https://github.com/xiaotangyuan528/inference-regression/commit/366bf56a0dcc2a644e432c1656775dc86b7dfc59) 固定[框架 bed332b](https://github.com/xiaotangyuan528/inference-regression/commit/bed332b77644f45ef4c22ad8f13b4181e0cdba06)。从 GitHub 未登录下载 .5 版，文件与发布前一致。[部署包校验值](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.5/tc02-a2.tar.sha256)为 `fa65cecf096cbe0cab67f0e19e7114dab4b592833a156207594d5ba112990f87`。
- 用公开下载的文件和 Python 3.9.9 模拟安装，核对镜像 ID、权重目录与 `--mode script` 一起使用时不会提示输入镜像或 DSH 密钥。同版复检、模型搬迁后的拦截与恢复均通过。手动入口已核对到 `systemctl start kvclient-daily.service`，系统服务与设备由测试替身提供。现场需要验证推理、逐层缓存和通知，单次手动运行无法证明定时器触发。
- 本次从 [UCM Fork 候选 0.1.0rc7](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc7) 实际下载并校验 Wheel，对应 UCM develop 提交 `1e04364c8c8c434da646546c911d4a0317ef14f8`。每日运行按当轮上游提交匹配候选，不固定使用 rc7。

## 05 下一步计划

### P0 五组用例接入每日看护

**最高优先级 · 2026-12-26**　[五组用例](../testcases/README.md)已有定义，默认[每日清单](../testcases/kvclient/suite.yaml)只启用 TC-02。[A5 站点](a5-ucm-daily.md)显式启用两组 UCM 和两组 Mooncake，已通过[四组正式定时验收](#四用例正式定时结果)。

| 用例 | 引擎与 Connector | 模型 | 独立验证进度 | 固定镜像与每日接入 |
|---|---|---|---|---|
| TC-01 | vLLM-Ascend ＋ UCM | DeepSeek-V4.1-Flash | [A5 Nightly 独立试跑](tc01-a5-trial.md)整 Block 写入 5/5、重启回读 6/6 | 已固定镜像，A5 已启用，[双用例同批通过](a5-ucm-daily.md#两分钟倒计时双用例同批通过) |
| TC-02 | vLLM-Ascend ＋ UCM | MiniMax-M2.7 W8A8 | [A5 脚本模式 rc13](tc02-a5-trial.md)逐层写入 4/4、重启回读 6/6。另有 [A5 Nightly 服务运行通过记录](tc02-a5-nightly.md#现场验证记录) | 已固定镜像，A5 已启用，双用例同批通过 |
| TC-03 | vLLM-Ascend ＋ Mooncake | GLM-5.3-Flash | [A5 独立 Script 首轮](https://github.com/xiaotangyuan528/inference-regression/blob/8636a0ac6680fc882bbb76191f69e18745d9aed5/docs/a5-trials.md)使用 rc4 插件，写入 4/4、重启回读 5/5 | [同镜像复跑和三组联调通过](a5-assembly-trial.md#2026-12-26-三组同批通过)，正式四组同批通过 |
| TC-04 | SGLang ＋ Mooncake | DeepSeek-V4.1-Flash | [A5 单组验收](#2026-12-26-a5-四用例正式验证)写入 4/4、重启回读 5/5 | 成品镜像已固定，正式四组同批通过 |
| TC-05 | SGLang ＋ UCM | GLM-5.3 | 待实测集中写入、重启后逐层加载 | 待固定、待启用 |

- [ ] **逐组跑通。** 五组均须实际经过 KV Client 和 FAKE，核对两次回答、缓存写入、重启后外部命中和加载证据。每组保留运行 ID、制品版本、配置及报告。预检通过不计入功能通过。
- [ ] **固定镜像。** 记录各组验证通过的 Docker 成品镜像完整 ID、引擎和运行依赖版本，复用同一镜像复跑。兼容且已验证的组合可共用镜像。模型权重由宿主机挂载，候选包独立更新。
- [ ] **接入每日看护。** A5 已启用 TC-01 至 TC-04，待 TC-05 独立通过后再接入。外网 A2 按[迁移验收顺序](a2-external-daily-review.md#建议的验收顺序)单独核对。五组都有通过记录后，才能报告该站点五组看护全部通过。

**出包与看护并行。** 出包侧负责构建和发布，看护侧按版本取包、核对清单和摘要、安装并执行验证。TC-01、TC-02、TC-05 使用 UCM ＋ KV Client Wheel。TC-03、TC-04 需要 Mooncake 插件及匹配的 Store 和 Master。[组装分支的取包策略](../scripts/daily/input_policy.py)按制品类型独立选择来源。本站点试跑使用当天 A5 Nightly Wheel 和固定版本 Mooncake 插件。下载位置、版本规则、清单或运行依赖变更时，双方共同验证兼容性。

### 功能与性能测试解耦（一期）

2026-12-31，框架提交 `0077be6`、`12c7c19`。功能与性能按用例独立开关，执行与判定规则见[联合测试说明](aisbench-performance.md)。性能范围仍限 A2 TC-02 的 Script、vLLM-Ascend、DP1、UCM 逐层加载与 FAKE。未配置 `tests` 的站点默认只跑功能。保留 A5、DSH 和原有 RC 放行条件。

- **依赖独立。** 在生成计划前解析开关。仅测性能时不读取功能题库或校验器，仅测功能时不检查或调用 AISBench。需要性能测试的推理镜像继续预装固定版本的 AISBench，公共性能模块统一校验和调用，运行时无需重装。
- **生命周期共享。** 同一用例共用一次制品安装、一套资源锁和引擎。功能回读与外部性能回读共用一次重启，HBM 预埋与测量保持同一进程。客户端并发不得自动改写引擎并发上限。执行前预览共享参数，执行后归档实际启动参数、工具版本、工作负载和请求摘要。
- **分项验收。** 性能能力不匹配或工具缺失时，保留可安全执行的功能计划，报告性能未完成。引擎或资源状态不明时停止依赖它的步骤。任一启用项未通过，整批不得报通过。仅性能通过可以证明定时任务完成了计划的测量，不能计入功能验收或 RC 放行。

以 `12cb6d7` 为对照，离线核对 A2、A5 和单镜像站点在 Script、DSH 下的 18 份功能计划及 36 条引擎启动命令。A2 四组 Script 在 Linux x86 CPU 上回放，纯功能与联合测试的 39 项功能断言一致。覆盖开关组合、题库缺失、参数冲突、客户端缺失或超时及清理失败。双关时跳过该用例，整批无可运行用例时拒绝执行。批次和验证边界见[一期回归记录](aisbench-performance.md#一期回归记录)。A2 真机与正式定时验收仍待完成。

2026-12-31，合入前两路独立模拟均复现了性能配置循环软链接阻断四组功能的问题。`3f8a6d8` 在共享路径检查处修复后，两路均确认文件和父目录循环只影响依赖该输入的测试项。A2 Script 纯功能与联合回放均通过 39 项功能断言，异常批次保留失败原因和资源释放记录。详见[合入前独立复验](aisbench-performance.md#合入前独立复验)。

- [ ] AISBench 独立工具包只读挂载留到二期再议。

### 制品组装与用例隔离方案

**2026-12-26 · A5 三组混合制品独立试跑通过。** 已对主线 `0f31e2d` 完成[五轮评审和基线验证](daily-assembly-review.md)。保持 A5 北京时间 03:00、Script、共享八卡、关闭通知、TC-02 → TC-01 的正式指派。保留现有 Workflow、Script 和 DSH 两条执行路径，不改出包仓。

**第一步。** 从独立试跑分支迁入已验证的 A5 权重约束、引擎适配和连接器证据。TC-03 的首轮实机结果为写入 4/4、回读 5/5。TC-04 和 TC-05 仅准备适配能力。合并规格后离线通过 585 项 Python、17 项 Node、Script 11 步以及 DSH 两轮回环。站点启用清单不变。

**联调交付。** [A5 三用例命令与核对清单](a5-assembly-trial.md)使用独立试跑包。首版 `34c1d0d` 在 A5 跑过前两组，第三组停在显存预检。加入[共享卡显存交接](daily-assembly-review.md#共享卡显存交接)后，复验三组全部返回 0。未发布安装器，未升级正式站点。脚本试跑和安装副本的离线证据见[交付复核](daily-assembly-review.md#13-交付复核)。

#### 组装与复用规则

站点指派用例、环境和编排策略。用例声明引擎、连接器、测试步骤与业务判据。组装器按连接器查找制品和安装方式，只解析已选用例实际依赖的制品。下面是本分支支持的 v2 配置示例。可写入 `config/nightly.yaml`，也可由站点按制品类型单独覆盖。替换某一项时需提供该项的完整策略。[独立三用例配置](../config/trials/a5-assembly.json)包含这台 A5 已核对的三个镜像和模型。旧安装请保持原配置。

```yaml
artifacts:
  wheel:
    source: nightly
    version: latest
  mooncake:
    source: release
    version: 0.1.0rc4
    master: managed
```

| 依赖 | 使用方 | 取包与安装 |
|---|---|---|
| UCM ＋ KV Client Wheel | TC-02、TC-01、TC-05 | 按北京时间业务日和机型选择当天已公开的最高整数序号，核对构建、清单和附件。没有合格包时禁止回退到旧版、PR 或 RC。 |
| Mooncake ＋ KV Client 插件 | TC-03、TC-04 | 暂用已验证的 FAKE 插件 `0.1.0rc4`，核对独立清单摘要、KV Client 源码和镜像内 Store 提交。待上游正式合入后再决定新来源。 |

每个批次按来源、制品类型、目标平台、版本和清单摘要锁定输入。相同输入首次下载并校验成功后供其他用例只读复用。各用例仍各自创建容器、安装、执行、收集证据和释放资源。临时文件、失败的探测和未完成的下载不得作为缓存命中。临时网络故障可在同一预算内重试，校验失败不得偷换版本。旧站点、固定版本回放和本地包入口保留原有约束。

#### 统一工作目录与按日归档

新装站点默认在 `/home` 下只创建一个 `kvclient-daily` 目录。安装、升级、准备镜像、预检、定时、手动和独立联调共用一个目录管理模块。入口传入站点、触发来源和业务时间，组装器给每个用例分配独立目录。用例只接收解析后的路径。新增用例无需新增目录规则。

以下是 v2 的可选配置。将 `root` 改为 `/data/zsx` 后，工作目录变为 `/data/zsx/kvclient-daily`。`--work-root` 和 `UCM_DOCKER_WORK_ROOT` 已经表示完整的工作目录，无需再次拼接名称。

```yaml
workspace:
  root: /home
  name: kvclient-daily
```

下图展示同一天的三次执行和次日的定时批次。时间为示例，目录名不代表实测结果。

```text
/home/kvclient-daily/
├── packages/                         下载的启动包、独立检出和准备镜像时的日志
├── cache/
│   ├── images/                       镜像层和断点文件
│   ├── wheels/                       已校验的 Wheel
│   ├── mooncake/                     已校验的插件
│   └── tools/                        引擎工具包
├── locks/                            跨日期的批次与设备锁
├── reports/ucm-daily/                旧安装已有的历史记录
├── 2026-12-25/
│   ├── daily-030000-fj1s0ka9/
│   │   ├── summary.json              最终批次及通知结果
│   │   ├── execution.json            通知与发布前冻结的执行证据
│   │   ├── plans/TC-02/case.json     运行前冻结的实际参数
│   │   ├── indices/TC-02             指向本用例的会话
│   │   ├── TC-02/
│   │   └── TC-01/
│   ├── manual-111000-g4pw9ywq/
│   └── trial-155800-4w7kw9qr/
│       ├── TC-02/
│       ├── TC-01/
│       └── TC-03/
│           ├── config/               托管 Store 配置及 Master 日志
│           ├── work/daily.abc12345/
│           │   └── <runId>/          步骤日志及 output/ 原始证据
│           └── report.json           本组结论、运行 ID 和制品摘要
└── 2026-12-26/
    └── daily-030000-y1n54ge7/
```

- **目录边界**　安装前预览最终绝对路径、挂载和权限。目录名只允许单个安全名称，拒绝越界、符号链接逃逸和不可写路径。下载命令、启动包解压、镜像准备和失败重试也遵循同一规则，避免在 `/home` 顶层散落 `kv-trial.*`、`kv-images.*`、`tc*-a5.*`。模型、Docker 数据、框架安装位置、站点凭据和调度状态沿用各自位置。
- **时间与身份**　在批次开始时固定北京时间业务日，取包、目录和报告共用该值。A5 使用已核对的补偿时间，跨午夜不换目录。按触发来源区分 `daily`、`manual`、`trial`，预检和仅构建分别标为 `check`、`build`。同秒重跑时以原子方式创建带唯一后缀的新目录。保留 `batch.*` 批次标识和各用例的 `runId`。目录名不能代替定时触发证据。
- **共享与隔离**　每批先按策略锁定制品身份，再查缓存。命中后复核摘要，未命中时先写临时文件，验证成功后原子入库。各容器只读挂载本组所需制品。各组独立使用工作区、日志和 FAKE 缓存，重启回读复用本组的写入数据。批次锁、物理卡锁和控制器锁保持稳定位置，避免跨天或换入口绕过互斥。
- **升级与保留**　安装器识别已有 `UCM_DOCKER_WORK_ROOT`、`UCM_DAILY_ARCHIVE` 和显式试跑路径，先预览映射，避免重复拼接 `kvclient-daily`。保留原归档和镜像缓存，可核验复用，升级不搬移、不删除历史文件。继续支持 `UCM_KEEP_DAYS`，只清理已过期且能确认归属的成功会话。保留在跑、失败、未完成、通知待确认的现场及批次摘要。共享缓存独立管理，禁止按日期递归删除整天目录。

**实现位置**

1. [路径解析](../scripts/daily/host_paths.py)、[批次创建](../scripts/daily/nightly.py)、[试跑启动包](../deploy/daily/wheel_trial.py)和镜像准备脚本统一使用上述路径。只读预览不创建执行目录。
2. [Docker 入口](../scripts/run-a2-docker-daily.sh)、[会话创建](../scripts/daily/session.sh)和[证据校验](../scripts/daily/case_evidence.py)同时支持两种布局。旧布局的 `batch.*/TC-02` 是索引文件，新布局的 `TC-02/` 是目录。新索引与用例目录分开存放，同步更新挂载和归属校验。只授权容器写入本组会话及必要的锁目录。
3. [状态与报告](../scripts/daily/batch_view.py)、[审计](../scripts/daily/audit.py)、[站点验收](../scripts/daily/tc02_acceptance.py)和[过期清理](../scripts/daily/retention.py)共用新旧布局的批次查询。用 `summary.json` 中的批次 ID、触发来源和开始时间定位，验证目录归属，遇到重复 ID 明确报错。默认状态查询保留正式看护范围，单独联调、预检和构建不覆盖正式结果。原报告路径及摘要保持原样。

**改造前复现**　2026-12-25 在 `39e4f71` 上分别用 Script 和 DSH 格式的临时报告模拟新旧批次并存。两种模式下，`daily.py status` 都只显示旧批次，按新 ID 查询和未完成批次审计均漏掉日期子目录，会话校验也拒绝嵌套路径。以下验收清单覆盖这些问题。本次仅验证现有查询逻辑，未执行推理。

#### 实施与验收清单

勾选表示独立分支代码和对应离线测试已完成。真机试跑、更新现网与接入新的每日指派分别验收。

- [x] **P0 统一目录。** 与制品组装一并实现路径解析、业务日、批次及用例目录、缓存和跨批次锁。先分配批次目录，再逐项组装。某组目录不可写时在批次汇总中记录该组失败，继续其他可用组。安装脚本和所有试跑入口不得自行拼接顶层临时目录。

- [x] **P0 独立组装。** 从站点指派、用例发现、配置解析、镜像探测、模型与资源预检开始隔离。首次安装与升级严格检查并支持回滚。日常执行对缺失、损坏或抛出异常的用例逐项记错，未启用用例不阻断已启用组。统一预览、安装、手动、原定时器和北京时间补偿入口的策略校验。
- [x] **P0 独立取包。** 按制品分别记录来源、版本、源码 SHA、清单及文件摘要。每个子进程仅接收自己的输入，GitHub 凭据留在宿主机。指定顺序时等待前一来源有结论，再依序执行。允许按就绪顺序执行时可先跑已就绪的插件用例。等包窗口按批次计时，A2 和 A5 正式定时补包每批最多一次。手动、预检和独立试跑只读。
- [x] **P0 独立执行。** 安装、启动、写入、重启、回读、断言、超时、报告解析和清理均须保留首个失败阶段及次要错误。每组都有单独结果，成功用例不得掩盖失败。无法确认资源释放时重新检查下一组资源，只清理本轮拥有的容器。整批无有效指派、归档盘不可写等公共故障明确报告，不能伪造通过。
- [x] **P1 环境与报告。** 迁入 TC-03 实跑所用的 A5 配置和证据采集。按用例管理独立 Master 的启动、就绪、重启期间存续和释放，兼容已配置的外部 Master。运行前重采共享显存并冻结实际预算，验收按同一份记录复核。归档、通知、服务核验按用例关联制品，保留历史报告可读性，混合来源或共享批次不放行 RC。
- [x] **P1 升级与兼容。** 联调新旧目录的报告查询、归属校验、通知、清理和回滚。核对 A5 驻留的 `/var/lib/kvclient-beijing-clock/beijing_schedule.py` 与框架版本。兼容旧入口或随升级备份并更新，演练回滚、下次 03:00 排期和同日防重。保持主机时间不变。
- [x] **P2 离线回归。** 已覆盖下表故障，通过 624 项 Python、17 项 Node 测试。Script 11 步无模型网关调用，DSH 在本地网关回环完成 7 和 12 次决策。五组模拟指派的串行与等包预算合计 66,000 秒，服务模板余量 6,000 秒包含显存复查等额外开销。启用前检查实际站点的服务时限。
- [x] **P2 三组联调。** [A5 独立试跑](a5-assembly-trial.md#2026-12-26-三组同批通过)按 TC-02 → TC-01 → TC-03 顺序执行，三组均通过。
- [x] **P2 A5 四组正式接入。** TC-01 至 TC-04 已固定成品镜像并通过[正式同批核验](#四用例正式定时结果)。TC-05 另按五组接入计划验证。

| 必测场景 | 预期结果 |
|---|---|
| TC-02 用例文件损坏、安装失败、引擎异常、断言失败或报告缺失 | TC-01、TC-03 在各自条件满足时继续执行。失败用例保留原因，整批不得通过。 |
| Wheel 缺失、限流或构建中 | TC-03 可先跑。等待期间不占卡，超时只影响 Wheel 使用方。不得将限流误判为缺包。 |
| 插件校验失败、Store 不匹配或 Master 启动失败 | 仅阻断对应插件用例，两个 UCM 用例仍可运行。 |
| 同包、同镜像或首次探测超时 | 相同制品只下载一次，独立运行 ID 和报告。后续用例可重新探测，不能继承临时异常。 |
| 默认根目录和自定义根目录，包含安装、升级、准备镜像、定时、手动和独立联调 | 两种编排均只在指定工作目录生成业务数据。基准目录无散落文件，原有模型、Docker 数据及其他用户目录不变。 |
| 主机快 8 小时、跨午夜、同秒重跑、跨入口争用同一张卡 | 目录日期与取包业务日一致，批次互不覆盖，锁仍生效。手动、联调和预检不计定时成功。 |
| 新旧报告并存、较新的联调批次、目录中断写入 | `daily.py status` 显示最近的正式执行，`report --batch … --verify` 可按 ID 查询两种布局，审计可找到未完成批次。服务核验仍以原始日志和批次路径为准。 |
| 单组目录创建失败、过期清理中断、路径越界 | 健康组继续运行，旧证据、其他批次、未完成任务、共享缓存及工作区外文件不被误删。 |

**部署复核。** 已在隔离 Linux 副本上用实际部署包验证自定义工作区的新装和旧站点升级。原站点以 `88d2193` 为基线。分别验证仅保留双用例、拒绝无固定来源的插件、显式追加第三组和恢复旧版。部署的补偿时钟脚本和本分支脚本均接受站点。模拟主机快 28,796 秒，`daily-030000-h5w656e8` 按北京时间归档，三组通过脚本回环和服务日志核查，回滚后保留新报告。主机、GitHub、NPU、Docker 和服务日志均由离线环境模拟。原 A5 服务、指派和时钟未改。

**升级边界。** `--add-case` 现在直接核对同目录 `daily.env` 中的制品相关字段，并将本次命令计划的配置变更应用到预览。保持固定 Wheel 时拒绝追加插件，明确切换到 Nightly 时按切换后的策略验算。切换前再次核对原文件，发现现场变动就停止。新增回归后共通过 Python 617 项、Node 17 项、Script 11 步及 DSH 两次回环。

**早期复核依据。** 主线 `edf3598` 的 Linux 离线基线通过 520 项 Python 测试、Node 回归和 Script、DSH 回环。模拟发现混合计划预览无错，但安装和两个定时入口都会拒绝。用已归档的 A5 Wheel `20261224002`（`ca0eb894`）与插件 rc4（`9ab97778`）复现了共用源码 SHA 导致的误拒。分别绑定来源后，模拟两种编排的输入交接通过。以上只证明基线与方案可行性，混合定时实跑仍待验证。

### 站点部署与发布验收

已按[解耦审查与实施清单](daily-decoupling-review.md#9-问题清单与实施顺序)分离用例与环境、批次选包、镜像准备和结果验收。各项改造以离线回归和实机证据分开记录。

### A2 与 A5 能否共用一个 Wheel

**待领导讨论，2026-12-23**　建议先用同一份候选包做跨机型对照。若功能和性能均达标，每个源码版本只发布一个 UCM + KV Client FAKE Wheel，减少重复构建、版本管理和错包风险。各站点继续独立固定推理镜像、驱动要求和模型参数。

| 讨论项 | 当前情况与建议 |
|---|---|
| 为什么分包 | [初版十包](nightly-wheel.md#十包统一发布的接入条件)下，UCM 两端均开启 PIN。KV Client 在 A2 开启，A5 关闭。950PR 曾在带 PIN 的内存注册路径返回 `107000`，现有证据只覆盖当时的运行栈。 |
| 如何验证统一 | 优先评估 UCM 开启 PIN、KV Client 关闭 PIN 的组合。A2 的独立试包已通过 TC-02，仍需正式包回归和 A5 跨机型复核。当前 Nightly 按芯片校验，跨机型试验单独安排，保留日常错包保护。 |
| 如何决策 | 确认目标机型、性能指标和允许回退幅度。核对推理答案、实际写入、重启回读、进程清理，再比较缓存读写耗时、吞吐和内存占用。达标后再统一版本、清单和选包规则。出现兼容或性能问题时继续分包。A3 若纳入范围，另补同包实测。 |

**本轮范围**　A2 暂无可用机器。A5 已核对 [TC-01 至 TC-04 正式定时批次](#2026-12-26-a5-四用例正式验证)。机型统一与[FAKE 和真实 ASU 共包](kvclient-wheel-backends.md)分开评审。

### 分阶段实施计划

| 顺序 | 执行内容 | 完成依据 |
|---|---|---|
| 1. 固定 A2 环境 | 按[下载说明](tc02-download.md)核对版本和 SHA-256，准备镜像、8 卡、权重、证书和通知配置。仅 DSH 需要模型网关 | 实际镜像完整 ID 已固定，预览只启用 TC-02，正式预检通过 |
| 2. 跑通 TC-02 | 在 A2 用固定镜像、W8A8-QuaRot、TP8 和 `script` 运行，保留当轮输入与报告 | 两次回答均符合预期，逐层写入、重启后外部命中及加载完成有证据，报告可复核，设备已释放 |
| 3. 解耦对照 | 对照[独立分支清单](daily-decoupling-review.md#11-独立分支验证记录)复测相同版本与配置 | 生效配置与启动参数一致，同名权重可分别定位，独立组故障不阻断其余就绪组。对照第 2 步复测 |
| 4. 验收定时看护 | 按[验收流程](nightly.md#a2-验收操作)执行一次异常演练，让下一轮由定时器触发 | [验收报告](../scripts/daily/tc02_acceptance.py)核对系统日志、候选、任务执行记录、答案、缓存证据、资源释放和两次实际收件 |
| 5. 扩大范围 | 按[五组接入计划](#p0-五组用例接入每日看护)核对已验证的镜像和清单，复测单仓缺包和单组异常 | 其他可执行组继续运行，汇总能定位各组失败原因，下一批可恢复 |
| 6. 迁移和发布 | 在蓝区核对硬件和镜像兼容性，替换通知适配器，在授权环境演练出包与放行 | 同一套用例和入口运行。缺组、错包或证据不足阻断 RC，重复执行不重复发布 |

升级前保留原部署版本、镜像 ID 和站点配置。回退时先暂停定时触发，确认没有执行中的批次，再恢复匹配的版本和配置。保留历史报告，预检无误后恢复调度。

### A2 服务代理、下载校验与通知 · 2026-12-17

- A2 的 `batch.tysvjndq` 已识别固定镜像、TP8 和 214.33 GiB 的 MiniMax-M2.7 权重，通知探测失败。暂时关闭通知后，`batch.9mng8vkr` 报告 `NOTIFICATION=disabled`，服务解析 GitHub 域名失败。终端则在证书链检查处停止。两条路径要分别处理代理和信任链。
- [站点配置](tc02-download.md#已有站点的通知代理和证书)统一管理通知策略和宿主机 HTTPS 代理。默认验证证书。必要时可以只为公开取包设置例外并固定可信清单摘要。制品校验、业务判定和通知策略相互独立。此类批次不能用于 RC 放行或完整交付验收。
- 工作站访问 GitHub，两种证书策略均选中上游 `1e04364` 对应的 `0.1.0rc7` 并复核清单。下载的 Wheel 摘要为 `61108afcd5d90f1d6bb28e108d9471cbf64e9c843e03cb32497ed5624fa6f86f`。本次未在 A2 启动服务。
- Linux Python 3.9.9、真实 Docker 的脚本编排演练中，关闭通知并设置清单摘要，TC-02（`5f326f5d-7fba-4188-b082-5ef6d04b4e80`）和临时扩展组均完成，服务退出码为 0。用例输入、模型推理、硬件和候选源使用模拟数据。未调用 DSH 模型网关，未发送通知。
- [版本 .6](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261217.6) 的[安装器 d07b7d5](https://github.com/xiaotangyuan528/inference-regression/commit/d07b7d543b698472a54bb3d706ba07e5e70d1f5c)固定[框架 2c080d3](https://github.com/xiaotangyuan528/inference-regression/commit/2c080d326fd1281f77affcc3f320ea13f463f2f5)。匿名回读 6 个发布文件，完整包 SHA-256 为 `ec5842aed21a2a69d8c3b9bf92e6f01db55c97ad5c2ccfc8771394b00b3bd9cd`。部署包在线下载与离线核验均通过。
- 在 Python 3.9.9 隔离环境中用[增量包](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.6/update-from-5.bundle)将 .5 更新到 .6，核对服务单元、定时器、站点模型配置、YAML 依赖均未改变。复测设置通知、导入模拟代理、恢复证书校验及离线计划。两种证书策略均通过本地代理路由测试。另用模拟设备与服务完成首次安装、同版复检和手动触发转交。A2 上的代理可达性、完整推理和缓存结果仍以现场批次报告为准。

**2026-12-21 独立分支的运行目录**　站点模板为 [config/a2-site.json](../config/a2-site.json)，引擎启停在 [managed-task.sh](../tasks/daily/managed-task.sh)，DSH 网关在 [run-dsh.mjs](../scripts/daily/run-dsh.mjs)。示例目录只保留兼容入口和示例配置。50 项入口与安装相关测试通过。隐藏示例目录后，脚本计划正常生成，DSH CLI 回环再次通过，未使用生产模型服务。

**逐组隔离验证**　`nightly.py` 控制阶段，`candidate_inputs.py` 分仓暂存候选包，`batch_cases.py` 管理单组执行和汇总，`ascend_devices.py` 读取卡状态与退出后的资源证据，Docker 入口持有设备锁。独立分支在 Linux 上通过 307 项 Python 和 17 项 Node 校验，包括损坏的压缩包、无效参数、资源检查异常和双重失败。

**动作、证据与制品**　[动作目录](../tasks/daily/scenarios.py)负责顺序、日志和报告槽位。[Connector](../tasks/daily/connector_adapters.py)按引擎、读写方式声明最低证据，探测与结果复核共用这份约定。[制品定义](../tasks/daily/artifact_specs.py)负责文件名、摘要、安装任务和配套版本。309 项 Python 与 17 项 Node 测试通过，覆盖两种包、五组配置和旧 `ucm` 标识。

**归档复查与发布**　`daily.py report --batch batch.批次号 --verify` 只校对当轮执行快照、用例定义及可选的 `verify.py` 内容摘要。复查不会重跑脚本，也不授予发布权限。v2 站点按启用范围计算执行配置摘要。发布日期变更不会重写历史结论，现行规则与快照不符时拒绝放行。发布配置缺失时保留可执行用例结果，阻断发布并报告配置异常。通知渠道按端点协议选择代理，验收仍分别列出调度、服务回执与人工收件。

**部署与工具版本**　[工具版本清单](../scripts/daily/toolchain.json)统一提供 Node、DSH 和 wrapt 的版本及离线 SHA-256。[打包工具](../scripts/daily/package_tc02.py)从指定的干净提交构建，在独立输出目录生成安装器。仓库内 `install.py` 不写发布包摘要，首次安装从 Release 下载。升级包只接受[兼容版本](../config/upgrade-bases.json)或相同提交。`--model` 保留单组升级，`--case-model` 按启用的用例编号校验路径，有共享路径冲突时拒绝更新。
