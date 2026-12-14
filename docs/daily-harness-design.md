# 核心功能每日构建守护 Harness 方案与进展

## 01 目标与当前进展

| 项目 | 汇报内容 |
|---|---|
| **目标** | 建设一套可复制、可维护、便于新增用例的每日构建 Harness，自动构建并安装 UCM＋KV Client Wheel，执行核心功能用例并归档结果。 |
| **进展** | 两条 GitHub Actions 已独立出包。每日任务按 Connector 下载同一 KV Client 提交对应的 Wheel 或插件。五组用例已有配置，整组尚未通过真机验收。 |
| **下一步计划** | 先在目标镜像验证 TC-05 的集中写入与逐层加载，继续固化推理镜像。分组验证启动、写入、回读，最后验收 Docker＋DSH 定时执行和通知。 |

### 框架和首批场景复核（2026-12-14）

从两个 Release 重新下载并核对完整 SHA-256，提交一致。Windows 本地验证覆盖 36 项 Python 测试，Linux inotify 实测跳过。17 项 Node 测试连续五轮通过，包含模拟 DSH 的源码和下载流程，以及下载失败阻断。该结果只覆盖框架和测试数据，不替代真机执行。无本轮 A2 运行 ID。

| 用例 | 本轮复核 | 仍需验收 |
| --- | --- | --- |
| TC-01 | 识别 UCMFAWAConnector 非逐层回调，保留外部命中、读写与文件证据 | DeepSeek 对应镜像、拓扑及实际回调 |
| TC-02 | 补充 HLA 真实初始化日志，并要求访问本轮新增 FAKE 对象 | 单机空闲八卡回读、逐层模式没有回退 |
| TC-03 | 检查本轮插件路径、逐层回调、外部命中及对象读取 | Mooncake Master、缓冲区注册、实际插件 ABI 和逐层数据传输 |
| TC-04 | 按页布局、外部预取及本轮对象读取联合判断 | 在目标 SGLang 版本确认整 Block 映射及指标 |
| TC-05 | SGLang＋UCM Direct Linker 集中写入、逐层加载。已核对 rc5（SDK 551b5d95）接口与生成配置，Windows 离线模拟覆盖任务完成和证据缺失，见 tests/daily_matrix.py | 在 Docker＋DSH 下验证 GLM-5.3、动态 Linker、ASU Store＋KV Client＋FAKE 和重启回读。暂无真机运行 ID |

正式入口为 matrix.py → run-a2-docker-daily.sh dsh → run-daily.sh → run-dsh.mjs → daily-wheel.json。按组核对运行 ID、退出码、步骤、清理结果和两份用例报告。任务执行失败与环境异常分别聚合。测试位于 tests/daily_integrity.py、tests/daily_matrix.py、tests/tc02_case.py 和 tests/daily.test.mjs。目标机 Docker、真实 DSH 服务、定时调度和通知尚未复验。

### 双仓出包和下载（2026-12-14）

两条独立的 ARM64 构建流水线均使用官方 develop 提交 `551b5d95bb8ed256f8a0932814929b34a5812cd0`。UCM Fork [构建 49234588305](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/49234588305) 发布 Wheel 0.1.0rc5。Mooncake Fork [构建 49234580879](https://github.com/xiaotangyuan528/Mooncake/actions/runs/49234580879) 使用 nrj868/Mooncake 提交 `80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c` 的接口头文件，发布插件 0.1.0rc1。两个版本都是 FAKE 预发布包。

使用 Windows 本地 Python 从两个 Release 实际下载，验证清单、版本、源码提交和 SHA-256，检查 Wheel 内容及插件解包、ELF 架构和四个动态库。未在本机执行 ARM64 插件加载或推理。后续在目标镜像验证插件 ABI、Master 连通性、写入和重启回读。正式入口仍为 Docker 加 DSH，定时运行待部署。见 [双仓候选包](daily-runtime.md#双仓候选包)。

### 首批用例自动化进展（2026-12-14）

TC-01 至 TC-05 已配置为独立 Docker 任务，批量入口按组调用 DSH，任务仍由 Workflow 逐步调度。见 [执行方法与证据要求](daily-additional-cases.md)。四个新增组合只完成离线模拟。Linux 文件访问、Mooncake 外部插件、SGLang 逐层能力及目标镜像需真机验证。TC-02 的候选包运行 ab85cf3a-a54b-4b3b-9e34-528c7bdb6a15 已完成下载安装，启动时可用显存不足，未验证重启回读。定时运行尚未验收。

### TC-02 用例接入

TC-02 的卡数、TP、逐层模式、请求和参考答案由用例配置声明。A2 Docker 入口接受逗号分隔的物理卡号，逐卡加锁，容器内按实际可见卡数预检。DSH 沿用每日 Workflow，独立调度构建、安装、启动、写入、重启和回读任务。用例按请求归档回答、指标差值和 FAKE 文件证据。接入实现以 A2 真机运行报告作为通过依据。启动方式见 [每日运行说明](daily-runtime.md)。

候选 Wheel 看护可按固定发布版本下载制品。下载阶段校验版本、SHA-256 和原生库，并将源码提交交接给后续任务。脚本与 DSH 共用安装和业务验证。首次 A2 组合验收以实际运行报告为准。

## 02 每日构建守护总体架构

将编排、环境准备、用例执行和结果归档做成可复用能力，让新增测试用例可以沿用已有流程。

```mermaid
flowchart TD
  T["手动入口／定时调度"]
  subgraph control["控制层"]
    C["Workflow 核心<br/>维护状态、校验动作与依赖"]
    A["动作选择<br/>DSH 或脚本"]
    C <-->|状态与决策| A
  end
  subgraph execution["执行层"]
    E["任务执行与产物交接"]
    B["构建 Wheel、安装、管理引擎"]
    U["执行业务用例、输出断言"]
    E --> B
    E --> U
  end
  subgraph environment["环境层"]
    R["Docker<br/>提供设备、模型、依赖和存储"]
  end
  F["运行收尾<br/>清理、归档、按策略通知"]
  T --> C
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
| **执行层** | 调用构建、安装和测试任务，核验上下游产物，采集业务断言。用例定义操作和通过条件，框架据此汇总运行结果。 |
| **环境层** | 提供镜像、设备、模型、依赖及存储。Docker 由宿主机准备容器后调用内部执行入口。宿主机负责最终归档和通知。 |

同一份 Workflow 和任务定义已经由两种编排策略驱动。正式用例能复用多少引擎管理、环境准备和结果处理能力，以实际接入记录为准。

## 03 核心流程与正式用例接入

### 一轮如何运行

```mermaid
sequenceDiagram
  participant T as 启动入口
  participant C as Workflow 核心
  participant D as DSH 或脚本
  participant E as 执行任务
  T->>C: 传入配置与运行 ID
  loop 按当前状态推进
    C->>D: 可执行动作与当前状态
    D-->>C: 提出下一步动作
    C->>C: 校验动作和依赖
    C->>E: 调用任务并交接本轮产物
    E-->>C: 状态、产物和断言证据
  end
  C-->>T: 清理结果与整轮结论
  T->>T: 归档并按策略通知
```

| 环节 | 当前做法 |
|---|---|
| **构建与安装** | 固定源码 SHA，构建并校验 Wheel，安装到本轮运行环境并核对 UCM 导入来源。 |
| **环境准备** | 使用本轮 Wheel 启动 vLLM-Ascend，等待服务就绪。 |
| **候选用例执行** | 发起真实推理并观察 KV Client 写入。保留 FAKE 后端缓存、重启引擎，再发送本轮请求，核对外部命中、加载完成和回复。 |
| **结果处理** | 运行 ID 关联源码提交、Wheel 校验值、决策和断言。前置失败时阻断下游，整轮仍按可用证据归档。通知独立记录。 |

### 本次评审须确认的测试方案

| 决策 | 会上要形成的结论 |
|---|---|
| **测什么** | 确定首批每日必跑功能、用例负责人和覆盖范围，确认现有缓存写入与重启回读是否纳入。 |
| **怎么测** | 为每条用例确定引擎与版本、模型、后端、数据准备、执行步骤及清理方式。注明哪些用例可共享环境，哪些需要独立运行。 |
| **什么算通过** | 明确每条用例的预期输出、必需指标或日志、证据对应关系及失败阻断条件。以缓存回读为例，推理成功、外部命中和 KV Client 加载分别需要对应证据。 |

### 正式用例的接入方式

1. **登记用例。** 拟增加用例清单，声明用例 ID、适用环境、执行阶段和是否必跑。现有候选用例可作为首个改造基准。
2. **实现操作和业务断言。** 同类用例优先复用 Wheel 安装、引擎启停和报告归档。涉及跨重启的场景在写入阶段保留请求与预期结果，回读时核对同一运行 ID 和用例 ID。需要切换环境或独立清理的用例通过单独任务运行。
3. **验收并记录接入成本。** 用例断言不满足时记录业务失败。服务未就绪、必跑用例未执行或缺少关键证据时记录未完成。分别记录首版清单与执行器的建设投入，以及单条用例新增文件、修改模块、环境适配与接入耗时。

## 04 阶段性验证与能力边界

| 验证项 | 证据与结论 |
|---|---|
| **A2 物理机 Docker＋脚本** | 运行 ID `9905df01-05a6-472d-b50a-01fc9b68faab`。同一套任务在单卡完成，缓存写入与重启回读通过，报告已落盘。宿主机通知连接失败或超时，验证暂缓。 |
| **新增用例能否低成本接入** | 公共构建、安装、执行和归档已有复用基础。首批正式用例、通用清单及阶段执行器待落地，接入成本待实测。 |
| **正式环境持续运行** | 已具备统一启动入口。目标环境的 Docker＋DSH 组合、每日定时触发和中断后下一轮恢复待验收。 |

当前缓存专项的验证范围是 **vLLM-Ascend 真机推理＋KV Client FAKE 存储后端**。正式验收范围由会议确认的用例和判定标准确定。

## 05 下一步计划

| 工作线 | 工作与交付 |
|---|---|
| **用例与框架** | 会上确认首批正式用例、执行步骤及通过标准。按用例实际需求实现最小清单和执行器，接入后检查证据完整性并记录扩展成本。 |
| **资源与部署** | 并行落实长期机器、算力、模型网关连通性、归档盘和每日调度入口。配置非交互凭据与定时任务。 |
| **上线验收** | 由正式调度器触发 Docker＋DSH，检查必跑用例按约定执行与判定、报告能追溯到源码和 Wheel，并验证异常中断后下一轮可运行。 |

### 附录 A　实现参考

[运行与部署说明](https://github.com/xiaotangyuan528/inference-regression/blob/2067017/docs/daily-runtime.md) · [Workflow 定义](https://github.com/xiaotangyuan528/inference-regression/blob/2067017/workflows/daily.json) · [任务交接定义](https://github.com/xiaotangyuan528/inference-regression/blob/2067017/tasks/daily/profile.json)
