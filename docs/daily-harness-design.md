# 核心功能每日构建守护 Harness 方案与进展

## 01 目标与当前进展

| 项目 | 汇报内容 |
|---|---|
| **目标** | 让五组核心场景共用一套 Docker＋DSH 每日看护流程。按 Connector 下载同一 KV Client 源码版本的 Wheel 或插件，验证推理回答和缓存链路，归档结果并通知异常。 |
| **进展** | 两个 Fork 已独立出包并验证下载。支持按启用范围拉包、校验固定 Docker 镜像、逐组执行 DSH、核对读写报告和通知回执。TC-02 基础推理已验证，固定镜像的定时全流程尚未在 A2 验收。 |
| **下一步计划** | 先用 TC-02 在 A2 定时验收拉包、固定 Docker、进程启动、推理与缓存读写、归档、通知和异常恢复。其余四组各自验证通过后逐组启用。蓝区复用同一服务，飞书在全链路验收后接入。 |

### TC-02 固定 Docker 流水线验收准备（2026-12-17）

- **两种下载方式**。浏览器移交使用同版的 `tc02-a2.tar` 和 `tc02-a2.tar.sha256`。在支持 HTTPS 下载的主机上还可执行 `bash download-tc02.sh --download-only`。本地 Bash 在系统代理和正常 TLS 校验下完成下载与校验。若站点要求代理，需为定时服务单独配置，终端网络设置不会自动传给 systemd。

- **仓库交付已核验**。部署包标签 [tc02-a2-20261217.1](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261217.1) 对应框架提交 [3fe69fe](https://github.com/xiaotangyuan528/inference-regression/commit/3fe69fef49ab1b9114f60f6164546d58554a7920)。四个附件均已通过公开 HTTPS 链接匿名下载并核对。`tc02-a2.tar` 共 236154880 字节，SHA-256 为 `5f7d79c0d396de21cc042421a059b1a1a6c25861f7359714984bfe19287fc748`。Linux 解包核对 8 个文件通过。重新从包内 bundle 克隆后执行 `git fsck` 通过。禁止远程 Git 操作和触发构建后，使用还原的代码成功匹配、下载并校验当时的候选 `0.1.0rc6`。这些结果只覆盖交付和取包。

- **当前状态**。本机未连接 A2。尚无固定成品镜像 ID、真实定时批次和 WeLink 收件证据。已确认的物理机结果仍限于 MiniMax-M2.7 FP8 基础推理。先验收这一组，其他四组与飞书都保持原计划。
- **下载部署**。通过[仓库 Release](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261217.1) 交付固定版本的框架、离线工具、校验文件和[操作说明](tc02-download.md)。[打包程序](../scripts/daily/package_tc02.py)仅收录已提交的框架和按 SHA-256 固定的工具。安装器只从本地 Git bundle 还原代码。绿区保持 GitHub 写入关闭，通过 HTTPS 读取上游提交、候选标签和包，无需远程 Git 操作。
- **候选包**。Fork 的[候选构建](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/49990602388)已生成 [0.1.0rc6](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc6)。已匿名下载，核对源码 `5e724b99cc4bdfeafbc208b05eea5b5c44465150`、清单和 Wheel SHA-256 `0499e00e37b7dc2a3c0f7df83348b8f015b2d7f68d47006714a895a8dbf1eaa7`。[同次推送的公共检查](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/49990602259)仍有 Black 格式和 C++ 测试编译失败。该包供验收使用。每批重新核对上游提交，缺少新候选时由蓝区出包。
- **下载路径复测**。Linux x86_64 通过 147 项 Python、17 项 Node 和 16 项 Docker 测试，覆盖仅下载、不覆盖旧目录、校验失败阻断和只读 API 选包。Docker 与 DSH 模拟批次 `d9d6adb3-67fe-48e6-b8fd-24c4347ef8cb` 通过。设备、推理和通知使用测试替身。
- **部署与核对**。[A2 操作说明](nightly.md#a2-验收操作)提供本机凭据配置、离线工具构建、异常演练与[验收报告](../scripts/daily/tc02_acceptance.py)。现场只需提供已经跑通过 FP8 的引擎基础镜像、权重、可用的 DSH 网关与密钥、小鲁班配置和可信网络。验收检查服务调用日志、定时触发、镜像 ID、8 卡占用与释放、选包和校验、写入和重启回读报告、失败恢复及两次通知。人工核实 WeLink 收件后独立记录 `tc02-acceptance.json`。单组验收不会发布周级 RC。
- **本地复测**。Linux x86_64 上通过 139 项 Python、17 项 Node 和 16 项 Docker 测试。完整模拟批次 `3d0fe0c9-044a-4636-80a2-b05509282dad` 使用 Docker 和 DSH，设备、推理、候选包与通知均为测试替身。ARM64 工具包额外用 QEMU 运行 Node 24.22.3 和 DSH 0.2.2-rc.1，回环 `4ef6e0e4-9810-4e3c-8ddd-9f25f81dc5eb` 完成 7 次决策，使用本地模拟模型服务。未连接 A2 时验收程序返回 `incomplete / no-real-batch`。本地索引为 `runs/tc02-rollout/` 的 `full-check.log`、`simulation.log` 和 `qemu-arm64.log`。

### A2 固定镜像与 TC-02 正式入口（2026-12-17）

- **部署约定**。首次部署用 `enabled_cases` 只启用 TC-02。其余组保留配置，未启用的仓库和资源不参与本轮判定。未指定清单的旧部署沿用五组。启用不足五组时周级 RC 不参与判定，不能更新发布页。
- **运行方式**。宿主机先校验并下载候选。每组按各自固定的成品镜像 ID 新建容器，模型和候选只读挂载。DSH 的 `download` 任务复核本批文件，安装只读取本地依赖。引擎、CANN、Python、Node 和 DSH 由镜像固定。设备驱动、权重、CA、网关和凭据由部署环境提供。
- **验收边界**。以定时器触发、同一运行 ID 的镜像和 Wheel、两次回答、KV Client 逐层读写、重启后命中本轮 FAKE 对象、资源释放和通知回执为依据。A2 用小鲁班，通知接口确认和 WeLink 实际送达分开核对。蓝区后续更换飞书适配，迁移时核对硬件兼容性，部署步骤见[正式运行说明](nightly.md)。
- **入口核对**。`kvclient-daily.timer` → `kvclient-daily.service` → `nightly.py` → `matrix.py` → `run-a2-docker-daily.sh dsh` → `run-daily.sh` → `run-dsh.mjs` → `cli.mjs run dsh`。候选包流程见 [daily-wheel.json](../workflows/daily-wheel.json)。DSH 缺失、镜像不符或必查证据缺失均计为未完成。
- **离线证据**。Linux x86_64、Docker 29.9.3 通过 129 项 Python、17 项 Node、16 项 Docker 测试。DSH 客户端回环 ID 为 `06b6de05-68b5-481f-8ae6-cf2a7e785e90` 和 `bbe6b560-f3e9-4ac8-bbc6-49434e56ab24`。另用真实 Docker 和 DSH 从批次控制器演练 TC-02，运行 ID `e2486e4b-4dcd-480a-a261-420531018fd3`，模拟写入 4 项、回读 6 项通过。发现并修复精简镜像缺少 `grep -z` 时无法确认引擎进程归属的问题。日志索引在本地 `runs/tc02-rollout/`。演练使用测试包、模拟设备、模型服务、推理和通知回执，未触发生产定时器。
- **上机待办**。在 A2 制作并锁定 ARM64 成品镜像，核对真实 FP8 权重和可独占的 8 张卡。确认可信 HTTPS、对应上游提交的候选包、真实 DSH 模型服务和小鲁班通道后，使用同一服务核对成功、异常、次轮恢复与定时触发。

### A2 单机 GLM 验证（2026-12-17）

- **同事已有的实测**。GLM-5.2 W4A8C8 在 8 张 910B3 上用 TP8 和专家并行跑通推理。vLLM-Ascend v0.30.0 经 Mooncake、KV Client 逐层写入文件型 FAKE，清空本地前缀缓存后读回。实测每卡权重约 46.89 GiB、KV Cache 约 7.85 GiB。原记录使用配套运行包，服务进程未重启。
- **本次实现**。[A2 单机预检](a2-model-probe.md)支持模型独立启动，提供同一版本的配套运行包时还可验证清缓存回读。两次请求分别检查答案，关联本轮写入对象的 Linux 读取事件和当前请求的日志。预检使用独立 Docker 诊断入口，结果不写入每日门禁。
- **当前边界**。TC-03 规划的 GLM-5.3-Flash 逐层模式与[该版本 KV Client 模型规格](https://github.com/ModelEngine-Group/unified-cache-management/blob/5e724b99cc4bdfeafbc208b05eea5b5c44465150/kv_semantics/docs/zh/guide/kv-client-user-guide.md#L339-L358)有冲突。同事的 Flash W4A8 单机 TP4 记录使用 bulk。评审前保留五组原始判据，建议对 Flash 验证 bulk，单独用 GLM-5.2 覆盖逐层。当前候选插件和引擎重启回读待目标机验证。
- **本地验证**。Linux x86_64 上通过 110 项 Python、17 项 Node、16 项 Docker 测试。另在隔离 Docker 中用模拟推理、模拟运行包验证两个入口的启动、请求、文件读取和容器清理。DSH 真实客户端连接模拟网关的主机回环 ID 为 `fe9ffae3-9136-4879-8b85-6fd33520992d`，容器回环 ID 为 `47991d07-a0ba-4285-a521-cc5736e89481`。本地索引在 `runs/a2-probe-check/`。上述结果没有使用 A2 卡。
- **正式调用链**。`kvclient-daily.service` → `nightly.py` → `matrix.py` → `run-a2-docker-daily.sh dsh` → `run-daily.sh` → `run-dsh.mjs` → `cli.mjs run dsh`，候选包任务由 `workflows/daily-wheel.json` 定义。正式环境仍需使用当轮候选包和真实模型服务验收。

### 自动出包与发布门禁（2026-12-15）

- [每日入口](../scripts/daily/nightly.py) 每批锁定一次官方 develop 的提交。[双仓协调](../scripts/daily/delivery.py) 对比两个 Fork 的最新清单。匹配就复用，缺包时可分别触发新版本并限时等待。单仓失败只阻断依赖该仓的组，不用旧包代替。缺少共同源码或 DSH 配置会阻断整批。
- [镜像预检](../scripts/daily/images.py) 支持按摘要拉取缺失镜像，校验 ARM64 镜像 ID、引擎和 Connector 依赖。用例独立进入 Docker＋DSH。单组配置错误、进程退出或报告缺失时，记录失败阶段，继续其他可运行的组。
- 启用五组时，五组全部通过才算当日整批通过。[UCM 周级门禁](../scripts/daily/promotion.py) 单独复核 TC-01、TC-02、TC-05 的决策、断言及同一 Wheel 的 SHA-256。周五开启发布后更新已有预发布页，保留原文件和下载地址。Mooncake 两组失败仍会导致整批未通过。此处不涉及绿区正式发布。
- 联网只读核对时，官方 develop 为 `308b8d22d92d51811575472b106f7c78d48f440f`。实际下载的 [Wheel 0.1.0rc5](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc5) 与[插件 0.1.0rc1](https://github.com/xiaotangyuan528/Mooncake/releases/tag/kvclient-mooncake-0.1.0rc1) 均来自 `551b5d95bb8ed256f8a0932814929b34a5812cd0`。两个 GitHub 预发布页的清单和文件摘要校验通过，但源码与本轮目标不符，均未入选。试算的下一版本为 0.1.0rc6 和 0.1.0rc2，仅在临时克隆中准备，未推送或更新 Release。
- Linux x86_64 通过 92 项 Python、17 项 Node、16 项 Docker 测试。该环境没有 Git，跳过的本地双仓原子推送测试已在开发机单独通过。真实 DSH 客户端使用模拟网关和任务，在 Linux 环境与隔离 Docker 中各完成六次任务决策和一次结束决策。运行 ID 分别为 `b21da87a-e124-44ae-a911-9f4417c44300` 和 `8992289e-f971-4915-b100-343bb5046c88`。本地记录在 `runs/offline-delivery/`，可按[无卡复测](nightly.md#5-无卡复测)重跑。
- 五组联调使用模拟设备与模拟 GitHub 接口。两个 Fork 的真实写入和自动触发、目标机上的五组 DSH 推理与缓存验证、周级 RC 实际更新均待验收。开关和宿主机凭据见[部署说明](nightly.md#2-首次安装)。

### 框架和首批场景复核（2026-12-14）

- Linux x86_64、Python 3.12.16、Node 24.22.3、Docker 25.0.3。干净代码快照共通过 103 项检查（70 项 Python、17 项 Node、16 项 Docker），无跳过。已验证用例配置与证据判定、Linux 文件访问事件、Docker 资源冲突、超时、清理和强制中断后的恢复。离线入口见 [复测说明](nightly.md#5-无卡复测)。
- 在隔离的 x86 Docker 内使用真实 DSH 0.2.2-rc.1 客户端，运行 ID `4e008f34-0b66-42f4-ab0e-8e2f1bbdc12a`。本地模拟网关返回动作，测试任务使用模拟数据，核对了六次 run、一次 finish 及截断响应重试。Linux 主机回环运行 ID 为 `54824313-59f9-4247-b1e2-cec35d48cb10`。回环目录随测试清理，可用 [回环测试](../tests/dsh_loopback.py) 复现。本次没有真实模型网关或 NPU 结果。
- 正式批次从 [nightly.py](../scripts/daily/nightly.py) 进入，先选择版本，再按组预检并调用 Docker。当时默认要求五组。分批启用后仅把已启用组计入当日结果。预检、独立调试或脚本模式均不能代替正式验收。

| 用例 | 本轮复核 | 仍需验收 |
| --- | --- | --- |
| TC-01 | 识别 UCMFAWAConnector 非逐层回调，保留外部命中、读写与文件证据 | DeepSeek 对应镜像、拓扑及实际回调 |
| TC-02 | 补充 HLA 真实初始化日志，并要求访问本轮新增 FAKE 对象 | 单机空闲八卡回读、逐层模式没有回退 |
| TC-03 | 检查本轮插件路径、逐层回调、外部命中及对象读取 | Mooncake Master、缓冲区注册、实际插件 ABI 和逐层数据传输 |
| TC-04 | 按页布局、外部预取及本轮对象读取联合判断 | 在目标 SGLang 版本确认整 Block 映射及指标 |
| TC-05 | SGLang＋UCM Direct Linker 集中写入、逐层加载。检查每个 TP 分片从第 0 层到末层的等待完成事件 | GLM-5.3 对应的 API、实际并行拓扑、FAKE 文件访问和重启回读 |

### 双仓出包和下载（2026-12-14）

两条独立的 ARM64 构建流水线均使用官方 develop 提交 `551b5d95bb8ed256f8a0932814929b34a5812cd0`。UCM Fork [构建 49234588305](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/49234588305) 发布 Wheel 0.1.0rc5。Mooncake Fork [构建 49234580879](https://github.com/xiaotangyuan528/Mooncake/actions/runs/49234580879) 使用 nrj868/Mooncake 提交 `80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c` 的接口头文件，发布插件 0.1.0rc1。两个版本都是 FAKE 预发布包。

联网复测曾出现读取包文件超时，已补充限次重试和断流测试，随后双仓实际下载再次通过。使用 Windows 本地 Python 从两个 Release 实际下载，验证清单、版本、源码提交和 SHA-256，检查 Wheel 内容及插件解包、ELF 架构和四个动态库。未在本机执行 ARM64 插件加载或推理。后续在目标镜像验证插件 ABI、Master 连通性、写入和重启回读。正式入口仍为 Docker 加 DSH，定时运行待部署。见 [双仓候选包](daily-runtime.md#双仓候选包)。

### 首批用例的真机进度

TC-02 在 A2 Docker 的候选包运行 `ab85cf3a-a54b-4b3b-9e34-528c7bdb6a15` 已完成下载和安装，服务启动未通过。单独 FP8 推理预检通过，尚无这组端到端回读通过的证据。其余四组已做离线模拟，仍需目标环境验证。参见[用例与证据要求](daily-additional-cases.md)。

## 02 每日构建守护总体架构

将编排、环境准备、用例执行和结果归档做成可复用能力，让新增测试用例可以沿用已有流程。

```mermaid
flowchart TD
  T["定时器／同一服务的手动联调入口"]
  N["按启用清单锁定提交，按需出包并下载校验<br/>检查资源，用固定镜像启动 Docker"]
  subgraph control["控制层"]
    C["Workflow 核心<br/>维护状态、校验动作与依赖"]
    A["DSH 根据状态与日志选择动作"]
    C <-->|状态与决策| A
  end
  subgraph execution["执行层"]
    E["任务执行与产物交接"]
    B["复核只读候选包、离线安装、管理引擎"]
    U["执行业务用例、输出断言"]
    E --> B
    E --> U
  end
  subgraph environment["环境层"]
    R["固定 Docker 镜像<br/>挂载设备、权重和候选包"]
  end
  F["复核已启用组的结果，归档并汇总通知<br/>启用五组后评估周级 RC"]
  T --> N
  N --> C
  C -->|派发已校验的任务| E
  R -.->|提供运行条件| E
  C -->|整轮结束| F
  style control fill:#DBEAFE,stroke:#2563EB,color:#172554
  style execution fill:#DCFCE7,stroke:#16A34A,color:#14532D
  style environment fill:#FFEDD5,stroke:#EA580C,color:#7C2D12
```

任务退出状态、产物和断言会回到 Workflow 核心，供下一轮决策使用。第 03 章时序图展示这条反馈路径。

| 层级 | 职责 |
|---|---|
| **控制层** | 读取 Workflow，维护运行状态，校验动作与步骤依赖。默认由 DSH 结合当前状态和日志提出动作，也支持脚本按规则选择动作。 |
| **执行层** | 调用下载、安装和测试任务，核验上下游产物，采集业务断言。用例定义操作和通过条件，框架据此汇总运行结果。 |
| **环境层** | 提供镜像、设备、模型、依赖及存储。Docker 由宿主机准备容器后调用内部执行入口。宿主机负责最终归档和通知。 |

正式批次使用 DSH。脚本模式仅用于明确指定的对照和排障。DSH 读取当前状态、可选动作与日志摘要。工具调用受限，框架按 Workflow 校验动作并执行。

## 03 核心流程与正式用例接入

### 一轮如何运行

```mermaid
sequenceDiagram
  participant T as 启动入口
  participant C as Workflow 核心
  participant D as DSH
  participant E as 执行任务
  T->>T: 按已启用组锁定提交，按需出包，下载并核验
  T->>T: 逐组核对镜像 ID、工具版本、设备和权重
  T->>C: 在本组容器内传入配置与运行 ID
  loop 按当前状态推进
    C->>D: 可执行动作与当前状态
    D-->>C: 提出下一步动作
    C->>C: 校验动作和依赖
    C->>E: 调用任务并交接本轮产物
    E-->>C: 状态、产物和断言证据
  end
  C-->>T: 清理结果与整轮结论
  T->>T: 汇总各组，复核周级 RC 条件并按策略通知
```

| 环节 | 当前做法 |
|---|---|
| **选包与安装** | 宿主机按需要下载 Wheel 或插件和 SDK，校验摘要后只读挂载。UCM 组核对安装来源。Mooncake 组核对接口提交、库文件及插件入口。两类包共享同一份 KV Client 提交号。 |
| **环境准备** | 主机按组检查镜像、卡号、显存、端口、模型分片和工作盘。Mooncake 组还检查 Master。容器启动 vLLM-Ascend 或 SGLang。 |
| **写入与回读** | 固定材料和问题，校验两次回答。写入后保留本轮 FAKE 目录，重启引擎并重放请求。检查实际读取的对象、回调和各引擎指标。 |
| **结果处理** | 每组记录运行 ID、清单摘要、决策和断言。组内前置失败阻断下游，其他独立组继续。汇总区分断言失败、未完成和编排违规。通知回执单独保存。 |

### 用例的接入方式

1. 在 [cases](../tasks/daily/cases) 声明模型和执行参数，在 [criteria.py](../tasks/daily/criteria.py) 定义写入与回读必须具备的证据，在 [nightly.json](../examples/nightly.json) 关联运行资源。加入正式清单的组不得缺跑。
2. 相同引擎和 Connector 复用下载、安装、启停、请求重放及归档。新路径按需在 [启动适配](../tasks/daily/launch_case.py) 和 [证据采集](../tasks/daily/cache_evidence.py) 中补充实现，增加成功、错误回答和缺证据测试。
3. 新增用例分别记录配置、业务代码、共用框架改动和实际耗时。现有五组说明公共流程可以复用，尚无跨团队接入成本数据。

## 04 阶段性验证与能力边界

| 验证项 | 证据与结论 |
|---|---|
| **A2 物理机 Docker＋脚本** | 运行 ID `9905df01-05a6-472d-b50a-01fc9b68faab`。同一套任务在单卡完成，缓存写入与重启回读通过，报告已落盘。宿主机通知连接失败或超时，验证暂缓。 |
| **新增用例能否低成本接入** | 五组共用任务接口和归档机制。新增引擎、Connector 和指标需要适配，实际维护成本待跟踪。 |
| **正式环境持续运行** | 已具备统一启动入口。目标环境的 Docker＋DSH 组合、每日定时触发和中断后下一轮恢复待验收。 |

首批覆盖 vLLM-Ascend 与 SGLang、UCM 与 Mooncake，五组都要求经过 KV Client＋FAKE。真实 ASU 盘框、正式发布精度和性能验证单独安排。

## 05 下一步计划

| 工作线 | 工作与交付 |
|---|---|
| **用例与框架** | 优先在固定成品镜像上跑通 TC-02，其余四组各自验证通过后再启用。对照请求、回答、缓存对象、读写完成记录和报告，校正实际引擎版本的指标映射。 |
| **资源与部署** | 落实长期算力、权重、网络、CA、模型网关和归档盘。通过预检后启动一次正式服务，确认部署参数。 |
| **出包与发布** | 先只开启自动构建，核对两个 Fork 的工作流、标签和下载文件。核对 UCM 三组的发布判定后再开启周五预发布页更新，验证重复执行不会重复发布。 |
| **上线验收** | 先核对 TC-02 的定时记录、版本、决策、报告和成功及失败通知，扩展后再核对多组汇总。复验单仓失败时另一仓继续、单组异常后其余用例继续，以及下一轮可正常运行。 |

### 附录 A　实现参考

[部署与复测](nightly.md) · [候选包 Workflow](../workflows/daily-wheel.json) · [任务交接](../tasks/daily/profile.json) · [批次证据核对](../scripts/daily/evidence.py) · [版本和下载](daily-runtime.md)
