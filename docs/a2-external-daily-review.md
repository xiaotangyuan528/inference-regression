# 外网 A2 每日看护迁移评估

2026-12-28 · 看护基线 `006365e` · [现有 A5 正式批次](daily-harness-design.md#四用例正式定时结果) · [A2 安装与验收](nightly.md#首先在-a2-跑通-tc-02)

**框架可以复用，A5 四组还不能直接搬到 A2。** 新机到位前，先确保每天有 A2 Wheel。到机后先用 TC-02 核对出包、取包、推理、定时和报告。四组迁移仍按 TC-01 → TC-02 → TC-03 → TC-04 验收，单组通过只代表第一步完成。

本评估沿用 Script、KV Client FAKE 和现有出包仓。A5 已不可用，保留历史批次和站点清单做对照。新 A2 的实际卡型、卡数、显存和网络尚未确认。下文的 910B3 八卡是当前模板条件。

## 之前登记的问题会影响哪一步

| 已记录的事项 | 对外网 A2 的影响 | 需要做的事 |
|---|---|---|
| [A2、A5 是否共用 Wheel](daily-harness-design.md#a2-与-a5-能否共用一个-wheel) | **缺少当日 A2 包会阻断 TC-01、TC-02**，同包决策可以后置 | 先沿用分包，保留 A5 发布。跨机型同包需另做功能和性能对照。 |
| [外部校时失败漏跑](daily-decoupling-review.md#外部校时失败导致看护漏跑) | **影响无人值守**。A5 在 12 月 27、28 日 03:00 均错过触发窗口 | A2 核对可信时间源和原生定时器。分别检查调度日志和当日批次，区分未触发、等包超时和用例失败。 |
| [切换环境、增删或替换用例](daily-decoupling-review.md#从定时触发到验收的变更范围) | **影响四组等价迁移**。镜像、并行参数、读写路径和验收证据会随配置变化 | 解耦分支已统一 NPU 变量名单，按实际传输方式复核证据。到机后补齐 A2 站点资源并核对 `imageId`、`resourceProfile`、`evidenceCollector`。A3 仍是模板。 |
| [资源锁三项](daily-assembly-review.md#资源锁遗漏问题) | **待实际验证**，尚未确认现场故障 | 分开核对异常退出后的容器与锁、冲突时立即退出是否造成漏跑、能否定位持锁进程。已有锁文件不等于仍持锁。 |
| [A2 真机、失败恢复和通知](daily-decoupling-review.md#执行记录) | 影响完整验收。原有 A2 单卡与旧 FP8 记录不能证明当前八卡 W8A8 通过 | 首轮可关闭通知。完整验收时再验证独占设备、异常后下一批定时恢复和实际收件。飞书可后续接入。 |
| [TC-05 接入](daily-harness-design.md#p0-五组用例接入每日看护) | 不影响现有四组。影响五组完成及 Wheel 放行 | 保留 GLM-5.3，单独验证 SGLang、UCM External Linker 和 KV Client。 |
| [Script 切换 DSH](daily-decoupling-review.md#从定时触发到验收的变更范围) | 不影响 Script 看护。DSH 和 RC 需要独立验收 | 有指派时核对 `strategy` 和显式 `mode` 一致。切换前验证网关、凭据、逐步决策及故障处理。 |
| [迁往官方出包仓](daily-harness-design.md#p0-官方出包接入前核对) | 更换机器可沿用现有 Fork。若同时迁仓，需先解决发布权限和来源绑定 | 确认由谁定时或补触发，分离 Wheel 与 Mooncake 的制品所有者。个人 Fork 的权限不能用于官方仓。 |
| [真实盘框与双后端](daily-decoupling-review.md#存储后端解耦) | 不影响 FAKE 看护。真实存储仍待评审及实测 | 确认接口、制品与运行库，核对单卡读写和重启回读。FAKE 的对象证据不能证明盘框有 I/O。 |

[原解耦清单 01–12](daily-decoupling-review.md#9-问题清单与实施顺序)已有[分阶段回归记录](daily-decoupling-review.md#执行记录)。[制品组装、按日归档、逐组隔离与显存交接](daily-assembly-review.md)已经实现。A5 正式四组 `batch.b08b6jzm` 通过，另一次联调在 TC-03 前等待显存恢复 16.63 秒后通过。A2 需复验，显存恢复等待与锁冲突重试是两个问题。

## 出包和调度

[出包工作流](https://github.com/xiaotangyuan528/unified-cache-management/blob/a9951ac8a41e6a9eff0492b3c1bf805f82eae8c5/.github/workflows/kvclient-wheel.yml#L187-L197)读取 UCM 官方 `develop`，在个人 Fork 构建和发布。北京时间 02:00 的计划每次由 `KVCLIENT_NIGHTLY_CHIP` 选择一种机型。两种包均为 Linux ARM64、CPython 3.12、FAKE，构建基线 CANN 9.1.0。UCM 均开启 PIN，KV Client 在 A2 开启、A5 关闭。[取包规则](../tasks/daily/nightly_contract.py)分别匹配 `+develop` 与 `+develop.a5`。

- **历史包可核验。** [12 月 23 日 A2 第 2 版](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-nightly/develop-20261223-2)由[手动工作流](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51230180636)生成。重新核对标签、构建成功记录、三份附件、摘要和 Wheel 内 425 个条目均通过，未安装。12 月 25 日的 [A2 preview](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51773403060) 不属于 Nightly。
- **选包结果。** 12 月 28 日查询[公开 Release 列表](https://github.com/xiaotangyuan528/unified-cache-management/releases)，用[实际选包器](../scripts/daily/nightly_wheel.py)回放当时可见的全部 20 条记录。12 月 24 至 28 日逐日能选到 A5，A2 五天都返回 `MissingNightly`。A2 仅查询、等待及校验，不能补触发，不能回退旧包。TC-03、TC-04 使用固定的 Mooncake `0.1.0rc4` 插件。[按指派顺序运行](../scripts/daily/batch_inputs.py)时，前两组因等包超时记为未完成后，后两组仍可独立执行。
- **建议两种机型每天分别出包。** 到机首测可由出包方手动选择 `target=nightly`、`chip=A2` 发布当日包，`daily_date` 留空。持续看护前让出包侧按机型和北京时间所属日期独立发布与去重。单改全局芯片变量会挪走 A5 的定时构建。A5 的[补包脚本](https://github.com/xiaotangyuan528/unified-cache-management/blob/1dc3d5763b3322e43687be36c51406c9931fba5a/.github/kvclient/dispatch_nightly.py#L219-L250)固定请求 A5，不能解决 A2 缺包。未变更工作流、仓库变量或凭据。

### 站点容易漏配的三项

1. **取包渠道。** [A2 模板](../config/a2-site.json)沿用套件默认的 TC-02，首次部署要显式选 `--nightly`。仅用模板且未设渠道，预览显示普通 GitHub 候选。确认 `daily.env` 中 `UCM_DAILY_WHEEL_CHANNEL=nightly`。服务从 `daily.env` 读取环境，独立确认 GitHub API、Release 附件、TLS 证书链和只读权限，不能用登录终端连通代替。
2. **触发时间。** 主机校准后优先使用[原生 Nightly 模板](../deploy/daily/kvclient-nightly.timer)，默认北京时间 03:00。安装不会自动启用。启用前[检查](../scripts/daily/nightly_timer.py)需通过 GitHub HTTPS 对时，偏差不超过 120 秒。原生定时按主机时钟触发，`Persistent=false`，关机错过不会自动补跑。A5 的 09:40 补偿排期不随部署迁移。
3. **等包窗口。** 模拟[正式取包调用](../scripts/daily/candidate_inputs.py)，A2 默认最多等 3,000 秒，每 300 秒轮询，手动和预检不等包。03:00 准时开始等包约到 03:50。12 月 27、28 日 A5 实际分别于北京时间 [05:20](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-nightly/a5-develop-20261227)、[05:48](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-nightly/a5-develop-20261228) 发布。以 A2 实际发布时间确定窗口，并将等包、串行执行和清理时间一起计入服务预算。离线预览中 A2 单组为 12,600 秒，四组沿用 3,000 秒窗口时为 41,400 秒，均低于模板的 72,000 秒。实际耗时和服务时限仍需现场核对。

## 逐组核对 A5 正式范围和 TC-05

将[正式清单](../config/sites/a5-daily.json)通过 `--site-plan a5-daily` 应用到 A2 时，[升级器](../scripts/daily/tc02_site.py)会因环境不匹配拒绝。只在临时副本里把 `environment` 改成 `a2`，计划能列出四组，但生成的参数存在下列差异。当前 [A2 环境](../environments/a2.yaml)只有 MiniMax 专用配置，其他组采用[通用绑定](../environments/bindings.yaml)和[默认连接器行为](../tasks/daily/connector_adapters.py)。

| 用例 | 离线对照结果 | A2 到机后要确认 |
|---|---|---|
| TC-01 · DeepSeek-V4.1-Flash | vLLM-Ascend ＋ UCM。A5 的 `deepseek-v41`、TP1/DP8 变为 `vllm`、TP8/DP1，与 TC-03 共用镜像别名 | 确认权重格式、Engram、单机容量和并行策略，必要时独立绑定镜像。验证整 Block 写入、重启命中和实际加载。 |
| TC-02 · MiniMax-M2.7 | vLLM-Ascend ＋ UCM。已有 [A2 W8A8-QuaRot TP8 配置](../environments/profiles/a2/profile.minimax-w8a8-tp8.yaml)。空模板组装时会因缺少 `images.minimax` 完整镜像 ID 停止 | 在 A2 准备相容的基础镜像并固定成品，核对权重、驱动及显存。A5 镜像带有专用兼容层，不能直接套用。旧 A2 FP8 启动记录不覆盖本配置。 |
| TC-03 · GLM-5.3-Flash | vLLM-Ascend ＋ Mooncake。A5 通过 `AscendStoreConnector` 采集 `layerwise_ranges`，A2 默认用 `DailyConnector` 逐层回调 | 验证 A2 支持的量化、分片及容量，核对逐层读写证据和外部命中。A5 的 MXFP8 权重及采集方式尚无本机结论。 |
| TC-04 · DeepSeek-V4.1-Flash | SGLang ＋ Mooncake。A5 的 `sglang-mooncake` 变为未固定的 `sglang`，实际生成 HiCache 参数，A5 通过的是 External Linker `direct_prefetch` | 要保持覆盖范围，须在 A2 验证同一预取路径、MoE 通信和读回本轮对象。仅 HiCache 通过不能代替原路径验收。 |
| TC-05 · GLM-5.3 | 未纳入 A5 正式四组。A5 试跑 `batch.z8pyqz1a` 在 UCM Direct Linker 组装 `NPUMLATokenToKVPool` 时失败，尚未验证 KV Client 读写 | 不能推断 A2 一定失败或成功。独立核对权重、缓存池及集中写入、逐层加载。 |

[既有 A2 权重评估](a2-model-feasibility.md)按单机 8 × 64 GiB 估算。先核实新机规格再选择权重。若确定需要多机，须另评估跨节点启动和资源协调。TC-03、TC-04 还要核对 Store 提交与插件清单指定的 `mooncake_sha` 一致、每组 Master 独立启动并在引擎重启时存续，结束后释放。

## 建议的验收顺序

1. **到机前验证供包。** 用当天 A2 正式发布的三份附件执行[隔离验包](nightly-wheel.md#先验证取包)，核对来源 SHA、目标机型、构建记录和摘要。若同时存在 A5 包，确认 A2 选包不会接受 A5 包。
2. **到机验 TC-02。** 确认 Linux ARM64、宿主机 Python 3.9 及以上、Git、Docker、systemd、驱动和容器 Python 3.12。核对默认权重目录 `/data/models/MiniMax-M2.7-w8a8-QuaRot` 或站点实际映射。当前模板按 0–7 号 910B3 共享八卡、每卡至少 58,000 MB 空闲、显存比例 0.85 预检。型号不同需先核实兼容性，再按实际值配置 `resources.card_model`。固定 `images.minimax` 后复跑，核对两次回答、写入 4 项和回读 6 项、资源释放。
3. **验定时和恢复。** 以同一站点的服务环境独立运行一次真实定时批次。在部署目录按批次查 `python3 daily.py report --batch <批次号> --verify --service`，对照业务日、`trial=false`、执行顺序、服务退出码、日志归属及功能和释放证据。共享卡、关闭通知可验证功能，完整 [A2 验收](../scripts/daily/tc02_acceptance.py)还需独占卡、异常演练后的恢复与实际收件。Script 不满足 [RC 放行条件](../config/release.yaml)。
4. **扩到四组。** 优先独立验证 TC-03，再核 TC-01 和 TC-04。为 A2 单独准备站点清单并固定每组镜像、权重和执行参数。全部就绪后按 A5 的正式顺序串行验收，核对两组共用当日 Wheel、两组共用固定插件，各组独立报告和资源释放。另测缺包和单组失败时其余就绪组可继续。

### 本次证据范围

核对了 `kvclient-daily.timer` → [正式服务](../deploy/daily/kvclient-daily.service) → [nightly.py](../scripts/daily/nightly.py) → [matrix.py](../scripts/daily/matrix.py) → [Docker 宿主入口](../scripts/run-a2-docker-daily.sh) → [容器编排](../scripts/run-daily.sh) → [用例任务](../tasks/daily/dispatch.sh)。Script 顺序执行下载、安装、启动、写入、重启、回读，不访问模型网关。DSH 使用 [run-dsh.mjs](../scripts/daily/run-dsh.mjs) 逐步决策。

在隔离 Linux 环境执行 `bash scripts/check-daily-offline.sh --dsh`，625 项 Python、17 项 Node 测试通过。Script 扩展用例回环 11 步，DSH 本地模拟网关回环分别为 7、12 次决策。另对照 A2 单组、四组、五组、DSH 与 A5 四组计划，复核了取包策略和连接器生成的参数。未在新 A2 执行推理、定时或收件，未调整 A5、出包仓或正式清单。
