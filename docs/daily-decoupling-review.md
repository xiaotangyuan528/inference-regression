# 每日看护框架解耦审查与实施清单

**2026-12-28 · [新增、删除、替换、迁移和切换模式](#从定时触发到验收的变更范围)** 已完成离线审查。常规用例接入、首次增加能力和正式启用的修改范围见[变更与回退对照](#变更与回退对照)。以下按日期保留历史记录。

**2026-12-22 · 首轮解耦已进入主线，默认清单仅运行 TC-02。** [主线快照](https://github.com/xiaotangyuan528/inference-regression/tree/85c9c6a381acb716ef156b0bdfb5ba98580974b3)包含首轮改造。本文保留原始审查和离线验证过程，后续选包、服务取证和分组试跑见[当前进展](daily-harness-design.md#01-目标与当前进展)。

[审查基线 443767d](https://github.com/xiaotangyuan528/inference-regression/tree/443767de865b8b7ff4105def4c66b05961edb68d) · [总体设计](daily-harness-design.md) · [TC-02 操作说明](tc02-download.md) · [实施清单](#9-问题清单与实施顺序)

## 本轮五项复核

2026-12-22 在 [4a01688](https://github.com/xiaotangyuan528/inference-regression/tree/4a0168886a1194a270bc6780b2cdc2cd95ff38e9) 上核对原问题，以下改动在 `codex/harness-composition` 离线验证后合入 `main`。下文其余章节保留上一轮评审记录。当前运行范围仍为 TC-02。

| 复核方向 | 变更与判据 | 可重复执行的测试 |
|---|---|---|
| 1. 共享显存 | 每卡 131072 MiB、最少空闲 76658 MiB、预留 8192 MiB 时，85% 上限对应本轮有效比例 51.5625%。启动和验收同用 67584 MiB 预算，最低空闲要求 75776 MiB。缺少原始快照或改写参数必须被拦截，禁止共享批次放行 | [资源与验收](../tests/test_resource_plan.py) |
| 2. 指派和部署 | 同时启用 TC-01、TC-02 时，单组手动入口仍可选 TC-02。六组环境与策略组合可离线预览。只改镜像别名不影响用例定义，更换真实镜像改变部署摘要 | [指派与预览](../tests/test_site_assignment.py)、[入口与资源](../tests/test_tc02_site.py) |
| 3. 用例和验收 | 临时增加同规格 TC-06 只改测试目录。替换 UCM 计数器只动适配器，旧指标和零增量不能让用例通过 | [用例目录](../tests/test_case_suites.py)、[适配器替换](../tests/test_site_assignment.py) |
| 4. 动作和数据 | 重启与回读可重复，按动作和题号保存请求、回答及缓存证据。收尾与复核按同一张任务图检查，缺样本、写入来源错误、伪造汇总均不通过 | [重复动作与题库](../tests/test_composed_actions.py)、[Script 与 DSH](../tests/dsh_loopback.py) |
| 5. 交付与隔离 | 只有 TC-02 时允许缺少 Mooncake 清单，加入插件组才要求对应摘要。安装按渠道读取凭据，本地留档不算已送达。部署工具下载链接不一致时提示修正。部署工具更新不依赖 Fork 的出包配置，也不修改候选流水线 | [工具包](../tests/test_release_kit.py)、[通知](../tests/test_daily_notifications.py)、[下载入口隔离](../tests/test_deployment_links.py) |

在 Linux 仓库根目录执行 `bash scripts/check-daily-offline.sh --dsh` 可运行脚本语法、部署入口、计划、Python、Node 和本地 DSH 回环检查。准备好 CPU 验证镜像后追加 `--docker`。实际硬件、定时来源、真实模型网关与通知收件沿用[正式验收说明](nightly.md)。

**接入成本**　复用已有引擎、Connector、规格和动作时，新增 `testcases/kvclient/TC-xx/case.yaml` 和说明即可独立试跑。可选本地 `data.json`、新场景及 `verify.py`。是否每日启用由套件或站点指派决定。新硬件需安装对应镜像和权重。新引擎、首个新动作或全新证据来源仍需实现适配器。

## 1. 评审范围与结论

**先把一次运行实际使用的配置确定下来，再拆分模型适配和批次执行。** 当前已经能通过测试目录复用同一场景、切换题库和追加断言。维护成本主要来自一项设置在多个地方被重新解释。例如，同一份权重由用例选型、站点定位、引擎生成命令、宿主机验收。四处必须使用同一份生效配置。

| 以后要做的事 | 当前能做到什么 | 改造后应改哪里 |
|---|---|---|
| 同模型换目录 | 站点可覆盖路径，多份权重共用模型名时可能互相覆盖 | 只改站点的权重映射 |
| 同场景换已支持的权重 | 用例、资源、预检和参数复核各自含量化知识 | 用例引用权重配置，兼容的设备和镜像可以沿用 |
| 新增同类用例 | 已支持独立目录、题库、附加断言及按清单启停 | 只改 `testcases/`，不动调度、执行器、环境或发布门禁 |
| 换引擎、Connector 或通知渠道 | 已有适配器，部分判断仍留在通用代码 | 已支持的能力改配置，新能力补对应适配器及契约测试 |

**优先做 4 件事。** 让预览与执行用同一组参数，让同名模型能选不同权重，让每个引擎按自己的参数规则验收，让一组配置错误只影响依赖它的任务。对应[清单 01 至 04](#9-问题清单与实施顺序)。

**本轮保持不变**　固定 Docker 镜像、TP8、现有候选包、脚本与 DSH 编排、通知策略、定时器和 RC 条件。没有启动 A2、发送消息或执行发布。第 1 至 9 节记录审查时的问题和建议。[分支验证记录](#11-独立分支验证记录)列出已实现内容。

## 2. 需求和假设

### 何时与真机结果对照

原计划在合入前对照 A2 报告。本轮先合入已完成离线验证的框架，实机验收独立跟踪。先在 A5 用固定镜像、脚本编排和 rc13 复验 [TC-02](../testcases/kvclient/TC-02/case.yaml)，对照旧版的写入 4 项与回读 6 项检查。A2 仍需在 8 张 910B3 上使用 MiniMax-M2.7 W8A8-QuaRot 和 vLLM-Ascend，通过 UCM 和 KV Client 向 FAKE 逐层写入，重启引擎后回读。两台机器分别保留证据。

**部署版本要单独记录。** [A2 部署包 20261221.2](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261221.2) 内的框架提交为 [b889395](https://github.com/xiaotangyuan528/inference-regression/commit/b88939560dd67ac82763171cf78d7171daf58d1a)。与本次审查基线相比，仅 `install.py` 和总体设计文档有差异。现场对照时填写实际部署提交，避免把仓库最新提交当作实跑版本。

| 比较依据 | 需要留在站点报告里的证据 |
|---|---|
| 同一轮输入 | 批次号、运行 ID、实际框架提交、Wheel 版本及摘要、镜像 ID、模型与量化描述摘要、设备映射、计划摘要 |
| 写入与回读 | 两次回答各自通过参考答案规则。写入阶段有 KV Client 和逐层写入证据及新建对象。重启后有外部命中、KV Client 加载、逐层等待完成、本轮对象被读取，且无读写错误 |
| 运行收尾 | `summary.json` 中本组通过，`execution.json` 可复核，容器已移除、设备释放已确认。保存首次启动与重启的参数及两阶段报告 |

**手动指定版本的成功记录可用于代码回归对照。** 定时触发、异常后恢复、可信下载和通知送达仍按[正式验收流程](nightly.md)独立验证。单次联调不作为 RC 放行依据。若实机发现阻断，单独定位和修复，避免在同一轮同时更换镜像、权重和执行逻辑。

## 3. 架构与模块边界

| 控制路径 | 当前实现 | 建议保留的职责 |
|---|---|---|
| 入口和计划 | [手动入口][daily]、[定时服务][unit] → [批次入口][batch] → [配置解析][plan] | 站点选择编排方式，套件选择用例，计划列出每组实际输入。指定版本的联调保留单独标记 |
| 环境和执行 | [预检][preflight] → [选包][inputs] → [逐组提交][matrix] → [Docker][docker] → [容器入口][inside] | 宿主机检查和锁定资源，每组新建容器，按计划只读挂载输入 |
| 编排和业务 | [控制器][controller] → [动作校验][state] → [任务分发][dispatch] → [探测与断言][probe] | 脚本按序选择，DSH 逐步提出动作。共用依赖检查、任务与验收规则，DSH 异常保留证据，不自动切换策略 |
| 结果和交付 | [执行归档][archive] → [RC 复核][gate] → [通知与服务退出][notice] | 分别报告业务结果、归档、放行与送达。保留原始失败位置和每组独立结果 |

目前两种模式都通过 [Node.js 运行入口][inside]加载 Workflow。`script` 使用 `cli.mjs` 按序执行，无需 DSH 密钥或模型网关。`dsh` 另行调用决策进程。后续拆分时要保留同一套执行及验收规则，单独验证两条动作选择路径。

配置职责建议按变化原因划分。**模型**描述名称、架构和解析器，**权重**描述量化格式、目录标识和校验规则，**环境**负责镜像、设备和显存预算，**用例**负责测试步骤和断言。新文件只在出现多处复用或独立变更时增加。

## 4. 正确性与一致性

下表为在基线代码上使用临时副本、模拟参数和本地函数调用得到的结果。复现均未修改当前用例清单。

| 编号 | 复现方法 | 实际观察与影响 |
|---|---|---|
| R1 | 通过 [引擎适配器][engine]生成写入和重启的参数，交给 [verify_engine_args][argv]。对照组使用 TC-02，临时组在 TC-05 配置副本中声明 W8A8、TP8 和示例权重元数据 | TC-02 参数复核通过。临时 SGLang 计划可编译，命令使用 `--tp-size`，复核却要求 `--quantization ascend` 和 `--tensor-parallel-size`，首次复核报量化参数不符。仅证明参数约定冲突，原 TC-05 没有声明这一量化组合 |
| R2 | 在 TC-01、TC-04 副本中为同名 DeepSeek 模型分别指定目录 A、B，再设置站点 `models[模型名]` | [路径合并][binding]先得到 A、B，随后两组都指向同一个站点路径。若两个引擎需要不同权重，现有按名称覆盖无法独立定位 |
| R3 | 在 [TC-02 资源配置](../environments/profiles/a2/profile.minimax-w8a8-tp8.yaml)保留 `HCCL_BUFFSIZE=512`，给 [matrix.submit][matrix] 传入已有值 `1024`，由模拟执行器读取子进程环境 | 计划值为 512，交给执行器的是 1024。`setdefault` 让已有环境优先。另在套件写 `mode: script`、站点设 `dsh`，套件字段被接受但未参与选择。应让预览明确显示生效值和来源 |
| R4 | 仅启用 TC-02，分别单改发布日及未使用的 Mooncake 提交号。比较 [configuration_digest][digest]，再用 [matching_scope][scope] 对照旧报告 | 两次摘要均改变。只改发布日后，旧报告的范围匹配返回假。正式复核仍应严格，历史业务证据应能单独回看 |
| R5 | 临时同时启用 TC-02、TC-03。先写入非法 TC-03 字段，再移走该组 `case.yaml`。另在仅启用 TC-02 时保留非法的 TC-03 草稿 | 字段错误能按组隔离。已启用文件缺失会让[目录发现][discover]整体失败。草稿有错时，即使 `--plan --case TC-02` 也返回 2，[预览][preview]仍显示 TC-02 可解析 |
| R6 | 向 [制品源加载器][sources] 提供只缺 Mooncake 节点的来源配置副本 | 整份来源表加载失败。当前模块导入时就校验两仓。单仓下载失败已有隔离，来源配置错误发生得更早 |
| R7 | 在 TC-02 副本中删除一项最低写入断言，保留另一项 | [计划编译][floor]拒绝该组合。保留这条保护。若拆分判据，由适配器自动提供最低项，测试目录只能加严 |
| R8 | 临时注册 HTTPS 通知端点，只提供 HTTPS 代理，使用模拟连接函数记录目标 | [渠道探测][channels]只读取 HTTP 代理，记录到直连端点。这是以后接入飞书前要验证的路径，未发真实请求 |

## 5. 并发与资源生命周期

继续按清单串行跑组。宿主机保留[批次锁][lock]和[物理卡锁][cards]，每组下载后、容器启动前复查资源。TC-02 要求已分配 8 张卡。新装和单次手动脚本默认共享，正式验收和 RC 放行要求独占，卡数不足记未完成。

后续让环境层负责一组任务从分配到释放的完整记录，包括物理卡和逻辑卡映射、启动前可用显存、容器身份、终止原因及释放结果。保留[按运行 ID 匹配容器][cleanup]及[退出后复查设备][release]。共享联调保留已有进程基线。对归属不明的进程只能报告，不能清理。

## 6. 故障与恢复

| 故障范围 | 期望处理 | 已有保护与剩余工作 |
|---|---|---|
| 单组缺权重或用例内容错误 | 记录出错用例和配置位置，其他就绪组继续，整批不能全绿 | 已有逐组预检。补 R5 的缺文件和停用草稿场景 |
| 一个仓库缺少候选 | 仅阻断使用该包的组，保留另一仓结果 | [双仓查询][resolve]已有隔离。补 R6 的来源配置错误，仍需同一上游提交 |
| 无法确定整批身份或资源归属 | 对冲突范围停止执行并报告，不猜测版本或横跨任务清理 | 共用上游无法定位、重复 ID、锁冲突、摘要不符均须保留原有保护 |
| 编排、业务、交付中任一失败 | 各留原始结论，并标明最早异常阶段 | 保留[任务分类][results]、`caseStatus`、`archiveStatus`、`rc`、`notification` 和 `serviceExitCode`。通知失败不得覆盖业务断言，重发不得重新运行推理 |

恢复测试使用临时目录和模拟容器。验证首组启动失败、第二组可继续、下一批可重新取锁。对缺失归档、未知回执和共享卡上其他进程均保留原始证据。失败演练与正式定时验收分别记录。

## 7. 性能与容量

| 限制 | 基线值 | 风险和建议 |
|---|---|---|
| [引擎就绪与单组总时限](../config/nightly.yaml) | 2,700 秒和 9,000 秒 | TC-02 首启和重启各加载一次，分别记录耗时和最低可用 HBM，依据新权重实测调整 |
| [单步配置][inside]及[执行上限][limits] | 3,600 秒 | 临时将 `ready_seconds` 设为 4,200、组时限设为 9,600 秒，旧版计划能生成，执行前展开配置时已拒绝。独立分支在预览阶段即指出冲突字段 |
| [Docker 等待][cleanup]及[服务时限][unit] | 单组总时限加 600 秒，服务 20 小时 | 5 组若都沿用默认值，单计 Docker 等待上限为 48,000 秒，即 13 小时 20 分钟。选包、资源预检和收尾另计。此为预算推算，实际执行时间未知 |

保留宿主机统一下载、按批次固定版本的方式。没有重复下载或预检瓶颈的实测数据前，保留启动前复检，也不新增并行调度或跨批次缓存。

## 8. 安全、兼容与可运维性

- **保留可信边界。** 宿主机持有交付凭据，脚本模式不访问 DSH 网关。只允许已注册动作和白名单变量。归档只留必要参数及摘要，禁止记录密钥、代理口令或原始环境。证书例外仍需独立可信清单摘要且禁止 RC。
- **兼容旧版。** 迁移期间兼容旧站点及现有 `install.py`、`update-tc02.pyz`、`daily.py` 入口。旧报告按原字段复核，缺证据时明确报告。回退时用相同框架、站点配置和镜像组合，保留原始批次。
- **明确安装器和框架版本。** [部署包生成器][pack]要求干净的框架模板。实测 `b889395` 的模板检查通过，`443767d` 的入口已写入发布摘要，直接作为下一版模板会被拒。默认打包分支仍是 `codex/kvclient-case-suites`。这是现有出包前置条件，已发布的安装包仍可使用。
- **保留放行策略。** [现行策略](../config/release.yaml)要求 UCM 三组、同一份 Wheel、DSH 和独立复核。脚本模式、单次联调、共享设备、未验证下载均不能放行。Mooncake 独立插件失败影响每日结果，UCM 按自身必测组复核。不得靠删除用例或更换通知渠道放宽门禁。

## 9. 问题清单与实施顺序

以下均为待办。优先级代表 TC-02 跑通后的实施顺序，影响程度按触发条件成立时的后果评估。沿用现有模块完成重构，每次只改变一处职责。表中的“已复现”指第 4 节所列离线行为。

### P0 先固定输入，消除计划与实际执行的差异

| 待办与影响 | 触发条件和证据 | 建议修改范围 | 通过条件 |
|---|---|---|---|
| 01 生效配置 · 高 | R3 已复现。站点变量与用例调优值同时存在，预览未解释覆盖关系 | [配置解析][plan]、[资源策略][policy]、[逐组提交][matrix]。一次解析白名单参数、覆盖来源和有效值，提交时不再二次选择。套件不决定编排模式 | 512 与 1024 冲突时明确取值或拒绝。预览、子进程与归档一致。密钥不进入报告，两种编排共用同一任务定义 |
| 02 权重与模型 · 高 | R2 已复现。[用例参数][checkpt]、[权重校验][quant]、[升级预检][upgrade]都识别量化类型 | 把模型名称、权重标识和站点目录分开。提供按权重标识的显式映射，保留无歧义的旧模型名映射。新装、升级和运行共用校验逻辑，保留宿主机和容器两处检查 | 同名模型的两份权重可分别定位。旧站点照常运行。错误 FP8、草稿模型或缺分片均在启动前拦截，升级失败不覆盖原配置 |
| 03 引擎参数与复核 · 高 | R1 已复现。[启动参数][engine]按引擎生成，[复核器][argv]则按量化名选择 vLLM 参数 | 由引擎声明支持的量化、TP 和专家并行组合。独立复核器按引擎解析实际参数，与冻结计划比较。保留两段启动证据 | 支持组合两次启动都可核对。未知组合在预检说明原因。刻意改错重启的 TP、量化或内存比例必须拦截 |
| 04 清单与失败隔离 · 高 | R5、R6 已复现。未选组和未用仓库仍可能影响所选范围 | [目录发现][discover]与[预览][preview]区分目录诊断、启用范围和单次选择。按使用的制品检查来源，保留显式全量检查 | TC-03 出错仍能独立执行 TC-02。启用项缺失必须记该组未完成，禁止静默跳过。全量检查呈现所有问题，缺必测组不得发布 |

### P1 结合其余四组的接入逐项处理

| 待办与影响 | 触发条件和证据 | 建议修改范围 | 通过条件 |
|---|---|---|---|
| 05 批次控制 · 中 | [批次入口][batch]同时处理计划、预检、选包、执行、归档和放行，内层回调还处理日志与资源复查 | 原入口保留批次状态推进，分出单组执行和结果汇总，复用已有选包、归档和放行模块 | 一组异常后下一组仍能执行。每一行保留最早失败阶段，回放旧报告得到相同结论 |
| 06 引擎运行与示例 · 高 | [engine.sh][wrap]直接调用 [managed-task.sh][managed]，DSH 调用 [run-dsh.mjs][dsh]，安装器读取 [站点示例][template]。移除示例会破坏运行或安装 | 将正式启停、网关适配和默认模板移入运行目录，示例改为薄入口。先核对打包依赖和历史命令 | 在不带 `examples/` 的临时部署副本验证新装、脚本、DSH 模拟决策及异常清理。原示例入口仍可使用 |
| 07 场景与证据 · 中 | R7 已复现。[场景][scenario]要求 `start` 和 `write`，新动作需登记依赖。[Connector][connector]、[探测][probe]和[缓存证据][cache]共同解释指标 | 适配器声明最低证据和采集方式，通用执行器只运行已登记动作并归档。题库、阈值和附加断言留在用例。保留 FAKE 限制 | 同场景新增一组只修改测试目录。答案错、命中缺失、只命中本地缓存分别有明确结论。TC-05 的集中写入与逐层加载使用各自证据 |
| 08 制品与 Connector · 中 | [分发器][dispatch]按 Mooncake 改写 Wheel 交接字段，[下载][download]、[矩阵][matrix]和[镜像检测][images]重复识别插件 | 分开声明 Connector 所需制品、制品的清单与交接规则、外部服务依赖。保持两条流水线独立。按组传入所需配置 | Wheel 组不要求 Mooncake Master。缺插件只影响依赖组。两类制品同时使用时核对同一 KV Client 源码及插件配套版本 |
| 09 设备与超时 · 高 | 第 5、7 节。旧版预览和执行前的单步时限检查有差异。资源检查分散在[预检][preflight]、Docker 和验收 | 统一派生就绪、单步、整组、清理和批次预算。由环境层负责设备分配与释放，控制层消费状态 | 矛盾配置在启动前指出字段。模拟超时仅停止本组容器，释放卡锁，下一轮可运行。保留 TC-02 八卡约束 |

### P2 在跨站点部署、接入飞书或调整发布规则时完成

| 待办与影响 | 触发条件和证据 | 建议修改范围 | 通过条件 |
|---|---|---|---|
| 10 归档与发布策略 · 中 | R4 已复现。历史验收会读取今天的站点和规则，[归档][archive]与[验收][scope]用途不同 | 分别保存实际执行输入、部署条件和发布策略的版本与摘要。历史回看使用本轮快照，重新放行必须独立校验现行要求 | 仅修改发布日期不改变历史业务结论。篡改候选或断言仍然失败。历史结果不能自动授权新版发布 |
| 11 渠道和调度证据 · 中 | R8 已复现。[渠道配置][channels]、[送达结果][notice]、[定时证据][timer]及[验收][scope]有各自职责，当前仅提供小鲁班和本地记录 | 按端点协议选择代理，分开保存发送回执、人工收件和调度证明。飞书待正式流程跑通后再接入 | 关闭通知时不访问通知服务。模拟 HTTPS 走正确代理。未知回执不改业务结论，本地记录不能冒充送达，手动触发不能冒充定时 |
| 12 安装与发布包 · 中 | 第 8 节。[打包模板][pack]和下载入口共用文件，[单组升级][upgrade]与多组 `--site` 入口不同 | 将无版本模板与生成的带摘要安装器分离，显式选择框架提交和工具版本。延续单组命令，多组按站点逐组绑定 | 从同一干净提交构建及复检，覆盖新装、重复升级、错误目录和多组配置。升级不改其他组、镜像或定时器 |

## 10. 结论与遗留事项

### 执行记录

- [ ] **A2 对照前**　登记 TC-02 的 A2 成功批次号、运行 ID、实际框架提交及报告索引。当前留空。敏感路径、完整日志和密钥留在站点。
- [x] **P0**　R1、R2、R3、R5、R6 已补离线回归，覆盖 01 至 04 以及 09 的单组预算。测试见 [test_harness_boundaries.py](../tests/test_harness_boundaries.py)。硬件对照和实际接入工时留到 A2 运行时记录。
- [x] **P1 离线**　临时新增同类用例验证了仅改测试目录的场景。完成批次隔离、动作目录、引擎适配、证据和制品规则的独立验证。
- [ ] **P1 上机**　其余四组依次独立验证，通过一组再加入一组。
- [x] **P2 离线**　复核历史报告、独立发布规则、代理选择、安装包重建和旧站点模拟升级。
- [ ] **P2 现场**　验收真实定时运行、失败恢复与通知。飞书在正式看护流程跑通后接入。
- [ ] **每次合入前**　对照本轮变更预计影响的字段，复核两种编排的任务顺序、关键参数和业务结论。运行 ID、时间戳、临时路径与计划摘要允许按实际变更。执行路径有变时用同一候选、镜像和权重在 A2 复跑。

暂不建设插件平台、并行调度器或新的编排语言。真实 ASU 与 AISBench 的正式版本验证保留独立范围。现有蓝区每日看护只使用 FAKE。

### 本次验证记录

| 验证 | 观察 |
|---|---|
| 仓库默认预览 / A2 示例预览 | 分别选择 `dsh` / `script`，均只启用 TC-02。A2 示例验证配置解析，现场固定镜像和权重仍以站点报告为准 |
| 五组预览 / 指定版本预览 | `--all` 临时列出五组，`scheduledCases` 仍只有 TC-02。`--case TC-02 --version 0.1.0rc10` 标记 `trial=true` |
| 离线验证 | 隔离 Linux，Python 3.12.16，Node 24.24.0。291 项 Python 测试、17 项 Node 测试通过，另执行第 4 节的临时对照 |
| DSH 回归 | 使用真实 DSH 命令行、本地模拟网关及模拟任务。TC-02 运行 `80c5e9fb-c995-4347-872c-7ebce3910ba7` 共 7 次决策。临时扩展组运行 `1bb2fbba-4792-47ed-9ce0-9f15c5ffd7ae` 共 10 次决策。均未调用现场模型服务 |

在具备依赖的 Linux 测试环境中，从仓库根目录复核计划及原有离线回归。R1 至 R8 为原始审查对照，现有针对性回归覆盖范围见下方分支验证记录。

```bash
python3 scripts/daily/nightly.py --plan
python3 scripts/daily/nightly.py examples/nightly.json --plan
python3 scripts/daily/nightly.py examples/nightly.json --plan --all
python3 scripts/daily/nightly.py examples/nightly.json --plan --case TC-02 --version 0.1.0rc10
bash scripts/check-daily-offline.sh --dsh
```

[daily]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/daily.py#L35
[unit]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/deploy/daily/kvclient-daily.service#L12-L13
[batch]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/nightly.py#L283-L516
[plan]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/plans.py#L263
[preflight]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/preflight.py#L253
[inputs]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/candidate_inputs.py#L37
[matrix]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/matrix.py#L48
[docker]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/run-a2-docker-daily.sh#L67
[inside]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/run-daily.sh#L51-L84
[controller]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/lib/controller.mjs#L3
[state]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/lib/state.mjs#L32
[dispatch]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/dispatch.py#L46
[probe]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/case_probe.py#L125
[archive]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/execution_archive.py#L6
[gate]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/promotion.py#L85
[notice]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/nightly.py#L519
[engine]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/engine_adapters.py#L16-L55
[argv]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/case_evidence.py#L22-L43
[binding]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/plans.py#L307-L320
[digest]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/plans.py#L359
[scope]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/tc02_acceptance.py#L52
[discover]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/plans.py#L230-L252
[preview]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/nightly.py#L580-L620
[sources]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/artifact_sources.py#L24
[floor]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/plans.py#L197-L204
[channels]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/notification_channels.py#L53
[lock]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/nightly.py#L652-L662
[cards]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/run-a2-docker-daily.sh#L39-L44
[cleanup]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/run-a2-docker-daily.sh#L127-L142
[release]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/preflight.py#L176
[resolve]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/delivery.py#L136
[results]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/lib/results.mjs#L17
[pack]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/package_tc02.py#L74-L103
[upgrade]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/tc02_site.py#L278
[policy]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/npu_policy.py#L16
[checkpt]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/case_config.py#L14
[quant]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/ascend_checkpoint.py#L7
[wrap]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/engine.sh#L6
[managed]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/examples/existing-vllm/managed-task.sh#L91
[dsh]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/examples/existing-vllm/run-dsh.mjs#L133
[template]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/tc02_site.py#L25
[scenario]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/scenarios.py#L5
[connector]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/connector_adapters.py#L48
[cache]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/cache_evidence.py#L70
[download]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/tasks/daily/download.py#L113
[images]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/images.py#L17
[timer]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/scripts/daily/scheduler_evidence.py#L25
[limits]: https://github.com/xiaotangyuan528/inference-regression/blob/443767de865b8b7ff4105def4c66b05961edb68d/adapters.mjs#L73

## 11. 独立分支验证记录

以上 R1 至 R8 描述审查基线，以下记录分支变更。验证不改变已发布到 A2 的安装包。

| 检查 | 本次调整 | 复核结论 |
|---|---|---|
| 01 配置 | 按环境、资源模板、站点的顺序合并白名单参数。站点通过 `resources.launch_env` 显式覆盖，计划显示每项来源 | 传入外部 HCCL 缓冲区变量也无法覆盖已解析的用例参数 |
| 02 权重 | [权重选择](../tasks/daily/checkpoints.py)支持可选 `checkpoint.id`。对应站点 `checkpoints` 字典，未配置目录时回到模型根目录下的用例指定子目录。未声明 ID 的旧配置保留 `models` | 同名模型的两份不同权重能分别挂载，错误量化不会改写已有配置 |
| 03 引擎 | 各引擎声明启动和复核需要的参数，复核首次启动与回读的实际命令 | vLLM 使用 `--tensor-parallel-size`，SGLang 使用 `--tp-size`，未注册的量化参数会在预览前被拒绝 |
| 04 隔离 | 逐组解析已声明的制品源和用例目录。未选组错误显示在 `inactiveErrors`，全量检查仍返回失败 | 删除 Mooncake 节点再启动全新进程，TC-02 可预览，`--all` 报 TC-03、TC-04 来源错误。共同上游错误仍会阻断 |
| 09 时限 | [时间预算](../tasks/daily/runtime_limits.py)在预览、预检和运行时统一解析 | 启动就绪上限小于单步上限，整组上限须覆盖本场景所有引擎启动，Docker 在其后保留清理时间 |
| 06 示例隔离 | Docker、安装器和 DSH 直接加载运行目录，旧探测程序保留在 tasks/legacy | 隐藏示例目录后仍可运行手动计划和 DSH 回环。兼容入口保留 |
| 05、09 批次与资源 | 引擎和 Docker 的限时分别下发。计划和报告列出逐组 Docker 上限之和、一次共用的构建等待窗口与仓库服务模板时限 | 组内失败可隔离，业务失败和后续释放警告分别留存。预算未包含下载、预检、归档等实际耗时，需核对目标机是否有 systemd 覆盖配置 |
| 07、08 动作、证据和制品 | 收拢动作顺序、日志、指标和插件安装规则，保留 FAKE 限制，按组合选择证据 | 两类候选不能互换，旧版 ucm 标识能解析到 Wheel。TC-05 逐层加载必须有所有分片的证据，普通前缀命中不能替代 |
| 10、11 归档、发布和通知 | 区分用例、部署和发布规则摘要，增加只读归档复核。按通知端点协议选代理，禁用时跳过连接。 | 变更周几发布不改变执行配置摘要。缺失规则、事后修改下载状态或变更校验脚本均不能放行。Linux 314 项 Python 与 17 项 Node 通过，另增规则缺失演练后 120 项针对性回归通过。 |
| 12 安装与升级 | 源码模板、发布安装器和允许升级的版本独立。固定 Docker 构建、宿主机检查、安装依赖共读一份工具版本清单。 | 升级保留原有站点设置。独立分支通过 320 项 Python 和 17 项 Node 测试。DSH 回环包含 7 次和 10 次决策，使用本地模拟服务。 |
| A5 可选环境 | 通过独立环境清单选择 `/home/models` 和 950 系列卡，依旧默认 A2。 | 156 项针对性测试通过，覆盖 910B3 和 950 模拟设备、混卡拒绝、相同断言和不同通信设置。 |
| A5 临时试跑 | 与已安装站点分开，使用同一计划和执行器 | 现场权重已加载，首次启动报 EZ1013。关闭融合后的结果待复测 |
| 950PR 进程表 | 兼容独立型号列与无 Chip 的进程行，保留旧格式 | 现场样本复测和 127 项针对性测试通过，未操作卡上原有进程 |
| 共享联调 | 默认共享，`TC02_SHARED=0` 可要求独占，可复用已校验工具包 | 模拟现场卡表和固定候选至 Docker 启动，未启用定时、通知或发布 |
| 共享显存预算 | A5 共享试跑默认按卡表计算预算，允许显式覆盖比例 | 与引擎参数一致，覆盖现场 HBM 快照和单卡不足 |

[查看 TC-02 在 A5 上的现场问题、Bug 分类及复测结果](tc02-a5-trial.md)。

### 共享显存调整后的回归

| 检查入口 | 结果与限制 |
|---|---|
| `bash scripts/check-daily-offline.sh --dsh` | 331 项 Python、17 项 Node 通过。真实 DSH CLI 配合本地模拟模型，TC-02 和临时扩展组分别完成 7 和 10 次决策。未连接生产模型网关 |
| `node --test tests/docker.test.mjs` | 使用临时 Docker 守护进程和 CPU 镜像，16 项通过。覆盖超时、强制结束后恢复、失败分类、决策协议和容器清理。另用缺少 sleep 依赖的测试镜像复现异常退出，确认超时与恢复两项明确报错且不再挂起。未验证 Ascend 驱动 |
| 离线包与升级 | 使用分支 `3b10055` 同一提交构建两次，文件摘要一致。模拟新站点、重复升级、固定版本和本地候选，错误摘要被拒绝。模拟服务和设备到 Docker 调用，未使用真机和生产凭据 |
| 现场设备输出 | 通过独立脚本和合成回归复核 950PR 的健康、进程列及 HBM。当前现场结果见 [A5 联调记录](tc02-a5-trial.md)，不能凭模拟数据确认 TC-02 通过 |

## 从定时触发到验收的变更范围

**2026-12-28 · 解耦分支已完成离线验证。** 新增同规格用例只需增加测试定义和说明，正式启用时再改一处生效清单。首次引入新引擎参数、存储协议或观测信号才需要扩展相应适配器。A5 当前已不可用，外网 A2 尚未到位。这里对比的是代码、计划和离线样本。

**为什么 TC-04 曾改动 10 个运行文件和 3 份环境配置**　[fa87924](https://github.com/xiaotangyuan528/inference-regression/commit/fa87924f91042b01c52644fdb8794ea449557013)带入新能力，包含昇腾 SGLang 运行配置、权重检查、通信参数和 Mooncake 直接预取的完成证据。[f239845](https://github.com/xiaotangyuan528/inference-regression/commit/f2398455b90f45da162ba3f23c10d50f049f4e04)正式启用时，除测试外只改了 [A5 站点清单](../config/sites/a5-daily.json)的镜像与启用顺序。[旧版 A5 正式批次](daily-harness-design.md#四用例正式定时结果)仅作为历史基线。

### 生效顺序和验收边界

1. **触发和选包**　[定时器](../deploy/daily/kvclient-nightly.timer)触发 [kvclient-daily.service](../deploy/daily/kvclient-daily.service)，以服务的环境文件和站点 JSON 运行 [nightly.py](../scripts/daily/nightly.py)。A5 当时另有[补偿调度器](../deploy/daily/beijing_schedule.py)。[指派](../tasks/daily/assignment.py)选定站点、清单和模式。[制品组装](../scripts/daily/batch_inputs.py)按来源独立选包、校验、缓存并锁定本批输入。只有可信定时、非预检、非试跑的 Nightly 批次会等包。A2 不补触发出包。
2. **次序和资源**　`assigned` 等前一来源有结果再按清单推进。Wheel 超时只影响其消费者，独立的 Mooncake 组可以接着运行。默认 `ready` 允许先运行已就绪的来源。[批次执行](../scripts/daily/batch_cases.py)逐组预检、按需管理 Master、检查显存交接和释放。清理失败要保留原始错误和清理状态，下一组仍需通过自身的资源检查。
3. **实际执行**　[matrix.submit](../scripts/daily/matrix.py)经[宿主机 Docker](../scripts/run-a2-docker-daily.sh)进入[容器](../scripts/run-daily.sh)。Script 走 `cli.mjs run script`，按序执行且不访问决策网关。DSH 走 [run-dsh.mjs](../scripts/daily/run-dsh.mjs) 逐步决策。两者都使用冻结任务图，经 [dispatch.sh](../tasks/daily/dispatch.sh) 与 [dispatch.py](../tasks/daily/dispatch.py) 调度，使用同一会话保留进程、写入来源及重启后的回读证据。
4. **收尾和验收**　[宿主机收尾](../scripts/daily/finalize.py)、即时收集和[归档复核](../scripts/daily/case_evidence.py)共用[样本检查](../scripts/daily/report_checks.py)。即时运行和归档复核还会逐次核对实际引擎参数。按批次在原站点运行 `python3 daily.py report --batch "$batch_id" --verify --service`，将 `batch_id` 设为实际批次号，例如 `batch.b08b6jzm`。

**正式定时验收要分别核对三项。** [报告复核](../scripts/daily/batch_view.py)可以验证一份如实记载失败的报告，[服务复核](../scripts/daily/service_review.py)也会单独列出定时器证据。

- 触发记录与目标业务日相符，`trial=false`、`serviceJournal=true`、`timerJournal=true`。没有批次先查调度日志，手工启动不能证明定时触发。
- 启用清单和执行顺序符合策略，`status=verified`、`caseStatus=passed`，功能和释放证据覆盖全部启用组。
- `service.result=passed`、`serviceExitCode=0`。通知、恢复演练和 RC 放行单独判断。

### 变更与回退对照

| 场景与阶段 | 修改位置与原因 | 可复用部分 | 验收与回退 |
|---|---|---|---|
| 复用已有能力，独立试跑 | 新建 `testcases/kvclient/TC-xx/case.yaml` 和说明，`id` 与目录相同。按需提供题库或附加断言 | 继承 [suite.yaml](../testcases/kvclient/suite.yaml) 的场景、已有连接器、资源绑定和工作流 | 用 `daily.py plan --case TC-xx` 对比本次与正式清单。指定用例试跑标为 trial，撤销新目录即可。仅增加目录不会自动排期 |
| 启用、调序、停用 | **只改一处有效来源**。有指派表改站点行的 `cases`，无指派表且站点有显式清单改站点 `enabled_cases`，其余改套件 `enabled_cases`。必须保留非空清单 | 继续使用已就绪的镜像、模型和制品。若需严格保序，站点设 `execution_order: assigned` | 对比 `scheduledCases`、`enabledCases`、`executionOrder`。还原原清单与顺序。[站点升级器](../scripts/daily/tc02_site.py)的 `--site-plan` 会拒绝停用旧组或覆盖已有资源，不能把它当成删除或跨环境命令 |
| 删除定义 | 先停用，再核对各站点、指派、`groups.yaml`、套件及 [放行规则](../config/release.yaml) 中对编号的引用，最后删除目录 | 保留共享模型、镜像、制品、场景与历史归档。删除不自动放宽 RC | 新计划无悬空引用，旧批次按冻结快照复核。缺少必选组时保持门禁缺项。回退时先恢复定义，再恢复清单 |
| 替换同编号或换编号 | 语义不变时修改该组场景、数据或判据。覆盖目标变化时建议用新编号并在原位置替换。更换资源时同时核对实际引用该别名的其他组 | 相同摘要的制品可以复用，每次运行重新取证。站点共享别名冲突时独立绑定 | 核对 `planSha256`、`deploymentSha256`、制品锁和新 run ID。旧批次不能充当新结果。回退定义和对应资源、清单 |
| 首次引入运行能力 | 将镜像、设备预算和已支持的 `engine_options` 放在 [环境](../environments/) 与 [绑定](../environments/bindings.yaml)。新参数类型、依赖或互斥条件才扩展[引擎适配器](../tasks/daily/engine_adapters.py)。新传输方式需在[连接器契约](../tasks/daily/connector_adapters.py)登记启动设置、采集与完成判据 | 沿用任务图、编排和批次服务。公共代码不按 TC 编号分支 | 用实际启动参数、完成回调和错误样本验两次启动。回退到配套的配置、镜像和适配器版本，保留原证据 |
| A5 → A2 → A3 | 分别使用站点 `environment`、`models` / `checkpoints`、`images`、`resources` 和对应环境配置。核对时间源、取包目标、ARM64、驱动、镜像、量化、显存和等待预算 | 同一用例定义跨站点复用。[A2 模板](../config/a2-site.json)按 TC-01 → TC-02 → TC-03 → TC-04 执行，Script、共享卡。[A3](../environments/a3.yaml)仅为部署模板 | 对比下表和[迁移清单](a2-external-daily-review.md)，先独立试跑，再验真实定时。回退本站配置，不能套用另一机型的镜像或校时偏差 |
| Script ↔ DSH | 无指派表时改站点 `mode`，有指派表时改 `strategy` 并消除显式 `mode` 冲突。DSH 需可执行文件、网关、模型和凭据，并核对超时 | 保持用例、设备、制品和验收不变。两种模式分别记录顺序或决策、依赖与清理 | 对比 `caseDefinitionsSha256`、`deploymentSha256` 相同而 `configurationSha256` 不同。拒绝非法动作，网关失败不自动降级。恢复原策略后另起一批 |
| FAKE → 真实盘框 | 单列[存储后端评审](#存储后端解耦)。需确认制品能力、站点参数、挂载和真实 I/O 证据 | 可复用场景与批次生命周期 | 本轮只验证 FAKE。真实盘框未接入，保留现有 FAKE 基线 |

### 已复现的问题和处理

| 优先级 | 离线反例与影响 | 实现与验证 |
|---|---|---|
| P0 误判通过 | 删除权重格式字段后，错误的 Mooncake 分层回调曾被接受。HiCache 和直接预取错配、重复配置键、用数字冒充布尔值也可能漏检 | 用引擎、连接器、逐层标志和传输方式选择采集器。两个启动阶段独立读取实际 argv，按类型核对传输配置并拒绝混用。直接预取要完成，只有提交信号不通过。分层范围还要核对日志字节区间。[七条路径交叉测试](../tests/test_transfer_review.py) |
| P0 证据缺失 | 写入两对象，回读前少了一件，单凭访问对象子集仍可过关。相同指标和标签先报错后报零，后值可覆盖前值 | [探针](../tasks/daily/case_probe.py)和[回放](../scripts/daily/report_checks.py)复用[取证规则](../tasks/daily/cache_evidence.py)。第 2 版按动作、题号和写入来源复算快照增量和阈值。写入新增对象须全部留存至回读前，实际访问可为非空子集。拒绝重复序列、计数器回退、缺少必要正增量和错误计数。不同 rank 独立聚合 |
| P0 动态并行度 | 冻结计划未固定 TP 时，八卡加载不能只凭一张卡的逐层回调通过。重启时附加未声明的 DP 也会改变实际布局 | 校验物理卡不重复、逻辑编号连续、卡数和 TP/DP 为正整数、TP × DP 等于卡数，收集与归档再核对主机观测。将核准的 TP 传给复核副本，保留冻结计划原摘要。[动态并行与隔离测试](../tests/test_daily_assembly.py) |
| P1 环境绑定与隔离 | 模型绑定损坏曾影响同引擎其他组。显式并行度、传输模式、量化、权重目录等可能被覆盖 | [计划编译](../tasks/daily/plans.py)先匹配适用范围，再核对最终值。A5 开启 `require_bound_profiles`，匹配后缺少配置会拒绝该组。未匹配的新模型仍使用引擎默认值。无法识别模型的绑定会影响该引擎，整份配置无法解析仍会阻止组装。[配置反例](../tests/test_harness_boundaries.py) |
| P1 重复维护 | 同一批 NPU 变量曾在 Python 校验和 Bash 透传中各维护一次 | [npu_policy.LAUNCH_ENV](../tasks/daily/npu_policy.py)统一 17 项，宿主脚本只读名称，读取失败、空输出、非法名称均在 Docker 启动前退出。代理、制品和 DSH 的传递范围独立保留。[两种模式与三种初始化方式](../tests/test_daily_host.py) |

**兼容和回退**　旧套件若在 TC-02 显式写死 `expert_parallel: true`，与 A5 的关闭要求冲突时会被拒绝。允许环境决定时去掉该显式字段，保留套件默认值，核对 A2 开启、A5 关闭。确有强制 EP 要求的用例应选兼容配置。第 2 版证据缺失不能降级为通过。仅留汇总的旧版报告保留旧校验能力，未知版本拒绝。回退代码时同时回退新增环境字段，保留历史计划与报告。原有放行范围不变，Wheel 仍要求 TC-01、TC-02、TC-05，并另受星期、编排模式和其他门禁约束。

### 离线实测和未验证项

2026-12-28 在隔离 Linux 环境对比基线 `3a2d8be` 与实现 `52b6c69`。逐站点对照五组用例，15 份用例计划摘要均未变化，首启和重启共 30 组传输参数及关联环境变量均一致。对照的是程序生成值，不包含硬件执行。

| 离线输入 | Script 和 DSH 两次预览的共同结果 | 到机前不能确认的项目 |
|---|---|---|
| A2 站点模板，Nightly | 只选 TC-02，TP8/DP1，`native_layers`，`imagePinConfigured=false` | 需填写 `images.minimax`、核对当日 A2 包、驱动、模型、显存和服务权限 |
| A5 历史四组清单，Nightly | TC-01 至 TC-04 依次为 `block`、`native_layers`、`ranges`、`direct_prefetch`，四个镜像均已固定 | 未在本版重新跑 A5，未核对 12 月 28 日批次的最终结论 |
| A3 模板，临时选同四组，清空 A5 路径与镜像 | 预览退出 2。Nightly 未配置 A3 目标，TC-01、TC-02 报错。TC-03、TC-04 仍生成 `layer`、`hicache` 计划 | 缺少机型制品和站点实证。A2 临时选择相同四组也会改变后两组取证路径 |

- 运行 `bash scripts/check-daily-offline.sh --dsh`，Python 643 项、Node 17 项全部通过。Script 本地回环 11 步，DSH 模拟网关分别 7、12 次决策。未访问真实网关、占用 NPU、发布制品或改变调度。
- [同规格新增测试](../tests/test_harness_boundaries.py)在副本中只增加 TC-90 目录并指派，复用原模型、镜像与流程。[替换与删除测试](../tests/test_daily_assembly.py)更改同编号定义时，仅该组计划摘要变化，仍可命中同一包。改用新编号、删除原定义后，原批次仍能复核，RC 必选组保持不变。
- 宿主机每次启动容器前用已有的 Python 读取一次变量名单。复核按题读取本地指标与对象清单，分层日志按记录区间读取。未新增模型启动、网络请求或占卡等待。大题库耗时未在真机量测。[资源锁](daily-assembly-review.md#资源锁遗漏问题)、[校时故障](#外部校时失败导致看护漏跑)和真实存储仍分别跟踪。

### 外部校时失败导致看护漏跑

**2026-12-28 · A5（Script）现场已确认，待解决。** 纳入本节第一步的调度与验收梳理。12 月 27 日、28 日北京时间 03:00 的两个触发窗口内，调度服务均连续记录可信校时失败，未启动正式看护。两次都只留下调度日志，没有批次报告。具体校时失败原因尚未查明。[现场记录](daily-harness-design.md#12-月-28-日切换至北京时间-0940)中的 09:40 批次由新排期触发，原问题仍在。

**原因与影响**　A5 主机当时快约 8 小时。[补偿调度器](../deploy/daily/beijing_schedule.py)在启动原定时器前依赖 GitHub 的 HTTPS 响应核对北京时间。校时失败后 systemd 每隔 60 秒尝试重启补偿服务。若整个 5 分钟窗口内都无法确认时间，恢复后会等待次日。此时 `kvclient-daily.service` 尚未启动，制品等待、用例执行和批次归档均未开始，仅查最近一份报告可能误读上次结果。

**后续评审**　评估校准主机后使用原生定时器，以及仍需时间补偿的站点如何处理断网。明确错过窗口后是否补跑、如何防止重复触发和跨日取错包。验收覆盖窗口内恢复、窗口后恢复和服务重启，确保每个计划时段都能查到执行结果或未触发原因，能区分调度失败、取包失败与用例失败。

### 存储后端解耦

**2026-12-28 · 待评审，未实施，待真实盘框验证。** 目标是同一用例按站点选择 FAKE 或真实盘框，复用写入、引擎重启和回读流程。硬件环境（A2、A3、A5）、编排模式（Script、DSH）和存储后端分别配置，按实际组合验证支持范围。[A5 正式清单](../config/sites/a5-daily.json)继续按 TC-01 → TC-02 → TC-03 → TC-04 运行 Script＋FAKE。

**配置边界**　用例定义模型、引擎、连接器、读写方式和业务断言。站点选择后端并提供依赖。例如，拟用 `storage.backend` 选择 `fake` 或 `hccp_kv_over_roce`，用 `storage.config_file` 和 `storage.operator_library` 指定配套配置与算子库。**这些是拟议字段，当前不能写入 `nightly.json`。** 已有 FAKE 配置和历史报告保持兼容。切换已支持的后端无需复制用例或按用例编号修改 Workflow。

先向存储侧确认接口。[HCCP KV-over-RoCE](kvclient-wheel-backends.md) 走 ASU 传输层，需配套的 `libhccp_kv_over_roce.so`。独立的 [NIDS 客户端](kvclient-nids-storage.md#后端选在哪一层)走 `asu_backend=nids` 和 `librdma.so`。若现场提供 AICPU 或 AIV 服务，按对应实现另行核对。UCM 的 `store_pipeline: ASU` 只表明使用 ASUStore，无法据此判定数据已写入盘框。

| 环节 | 当前约束 | 拟议改动与验收要求 |
|---|---|---|
| 用例组装 | [套件](../testcases/kvclient/suite.yaml)默认 FAKE，[计划校验](../tasks/daily/plans.py)只接受 FAKE | 每组生成一份生效配置。按目标平台、引擎、连接器、制品和后端检查兼容性。显式选择真实后端后，缺依赖或不支持就报告该组未完成，禁止静默退回 FAKE。 |
| 每日构建与取包 | [Nightly 校验](../tasks/daily/nightly_contract.py)和[制品缓存](../scripts/daily/artifact_cache.py)固定 FAKE | 沿用[同包双后端决定](kvclient-wheel-backends.md#1-当前决定)。HCCP 合入官方 `develop` 并核实能力后，同一源码、构建目标和 ABI 共用一份 Wheel，算子库单独交付。按清单和摘要校验后复用，旧清单仅按 FAKE 处理。独立试验包不得替换正式候选。 |
| 容器与启动 | [启动任务](../tasks/daily/managed-task.sh)创建 FAKE 目录并调用 [fake_store.py](../tasks/daily/fake_store.py)。[Mooncake 适配器](../tasks/daily/connector_adapters.py)另写 FAKE 配置 | 由后端适配器生成配置。[Docker 入口](../scripts/run-a2-docker-daily.sh)只读挂载所需配置和库，预检版本、ABI、设备映射、链路和测试空间权限。多卡按进程核对逻辑设备。使用 `asu_config_path` 时以外部配置为准。地址和凭据仅留在站点。 |
| 业务断言与取证 | 部分用例直接要求 `new_fake_objects`，[缓存取证](../tasks/daily/cache_evidence.py)依赖本地文件事件 | 用例要求本轮写入成功、重启后读到本轮对象。由后端适配器提供证据。FAKE 继续检查新增文件和读取事件，真实盘框核对实际收发完成记录。保留[公共回读判据](../tasks/daily/criteria.py) `written_objects_read`。 |
| 归档复核 | [宿主机复核](../scripts/daily/case_evidence.py)对指定命名空间的 UCM 配置调用 FAKE 校验 | 报告分列制品编入的能力、站点选择、实际后端和验证结论，关联运行 ID、制品与算子摘要。复核时比对计划、实际加载信息和脱敏读写记录，后端不一致不得通过。 |

**真实盘框的通过条件**

1. 使用授权的测试命名空间。每批、每组使用独立键前缀或等效隔离方式。同组写入与重启回读保持一致，排除历史命中。只回收本轮创建的对象，或按约定到期回收，禁止清空共享空间。
2. 留存实际后端初始化、写入完成、重启后外部命中及读取完成的证据。用请求标识和对象键摘要关联两阶段。保留回答正确、无缓存错误及逐层等待等用例断言。仅有建链成功、HTTP 200 或全局命中数增长均不足以通过。
3. 缺少可复核证据记为 `incomplete`，已执行的业务断言不通过记为 `failed`。模拟缺库、接口不匹配、盘框不可达及超时，核对失败归属和资源释放。仅阻断受影响的组，资源可安全复用时继续其他就绪组，整批保留失败结论。

**建议联调顺序**

1. 先按[现场接口](kvclient-nids-storage.md#先向盘框侧确认接口)选择匹配的工具。ASU 传输路径使用配套的 `kv-test`，独立 NIDS 路径使用 `kvcTestTool`。单卡验证建链、内存注册、写入、存在性检查和读回内容一致。
2. 独立试跑 [TC-02](../testcases/kvclient/TC-02/case.yaml) 的 MiniMax-M2.7 W8A8 八卡逐层读写，再验证 [TC-01](../testcases/kvclient/TC-01/case.yaml) 的 DeepSeek-V4.1-Flash 整块读写。逐组核对重启回读、归档复核及切回 FAKE 的回归结果。
3. TC-03、TC-04 单独核对 Mooncake 插件链接的 KV Client SDK、后端配置和缓冲区注册。更新 Wheel 不会更新插件。TC-05 的 SGLang＋UCM 适配另行验证。仅将通过独立验收的组合提请加入正式清单，Script 结果不能代替 DSH 验收。
