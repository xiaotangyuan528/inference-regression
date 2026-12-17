# 每日看护历史验证记录

截至 2026-12-17 用例分层改造前的历史材料。以下版本号、清单和运行结论对应当时的提交。当前启用范围与部署入口请看[框架设计](daily-harness-design.md)和[最新下载说明](tc02-download.md)。

## TC-02 固定 Docker 流水线验收准备（2026-12-17）

- **两种下载方式**。浏览器移交使用同版的 `tc02-a2.tar` 和 `tc02-a2.tar.sha256`。在支持 HTTPS 下载的主机上还可执行 `bash download-tc02.sh --download-only`。本地 Bash 在系统代理和正常 TLS 校验下完成下载与校验。若站点要求代理，需为定时服务单独配置，终端网络设置不会自动传给 systemd。

- **仓库交付已核验**。部署包标签 [tc02-a2-20261217.1](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261217.1) 对应框架提交 [3fe69fe](https://github.com/xiaotangyuan528/inference-regression/commit/3fe69fef49ab1b9114f60f6164546d58554a7920)。四个附件均已通过公开 HTTPS 链接匿名下载并核对。`tc02-a2.tar` 共 236154880 字节，SHA-256 为 `5f7d79c0d396de21cc042421a059b1a1a6c25861f7359714984bfe19287fc748`。Linux 解包核对 8 个文件通过。重新从包内 bundle 克隆后执行 `git fsck` 通过。禁止远程 Git 操作和触发构建后，使用还原的代码成功匹配、下载并校验当时的候选 `0.1.0rc6`。这些结果只覆盖交付和取包。

- **当前状态**。本机未连接 A2。尚无固定成品镜像 ID、真实定时批次和 WeLink 收件证据。已确认的物理机结果仍限于 MiniMax-M2.7 FP8 基础推理。先验收这一组，其他四组与飞书都保持原计划。
- **下载部署**。通过[仓库 Release](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261217.1) 交付固定版本的框架、离线工具、校验文件和[操作说明](tc02-download.md)。[打包程序](../scripts/daily/package_tc02.py)仅收录已提交的框架和按 SHA-256 固定的工具。安装器只从本地 Git bundle 还原代码。绿区保持 GitHub 写入关闭，通过 HTTPS 读取上游提交、候选标签和包，无需远程 Git 操作。
- **候选包**。Fork 的[候选构建](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/49990602388)已生成 [0.1.0rc6](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc6)。已匿名下载，核对源码 `5e724b99cc4bdfeafbc208b05eea5b5c44465150`、清单和 Wheel SHA-256 `0499e00e37b7dc2a3c0f7df83348b8f015b2d7f68d47006714a895a8dbf1eaa7`。[同次推送的公共检查](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/49990602259)仍有 Black 格式和 C++ 测试编译失败。该包供验收使用。每批重新核对上游提交，缺少新候选时由蓝区出包。
- **下载路径复测**。Linux x86_64 通过 147 项 Python、17 项 Node 和 16 项 Docker 测试，覆盖仅下载、不覆盖旧目录、校验失败阻断和只读 API 选包。Docker 与 DSH 模拟批次 `d9d6adb3-67fe-48e6-b8fd-24c4347ef8cb` 通过。设备、推理和通知使用测试替身。
- **部署与核对**。[A2 操作说明](nightly.md#a2-验收操作)提供本机凭据配置、离线工具构建、异常演练与[验收报告](../scripts/daily/tc02_acceptance.py)。现场只需提供已经跑通过 FP8 的引擎基础镜像、权重、可用的 DSH 网关与密钥、小鲁班配置和可信网络。验收检查服务调用日志、定时触发、镜像 ID、8 卡占用与释放、选包和校验、写入和重启回读报告、失败恢复及两次通知。人工核实 WeLink 收件后独立记录 `tc02-acceptance.json`。单组验收不会发布周级 RC。
- **本地复测**。Linux x86_64 上通过 139 项 Python、17 项 Node 和 16 项 Docker 测试。完整模拟批次 `3d0fe0c9-044a-4636-80a2-b05509282dad` 使用 Docker 和 DSH，设备、推理、候选包与通知均为测试替身。ARM64 工具包额外用 QEMU 运行 Node 24.22.3 和 DSH 0.2.2-rc.1，回环 `4ef6e0e4-9810-4e3c-8ddd-9f25f81dc5eb` 完成 7 次决策，使用本地模拟模型服务。未连接 A2 时验收程序返回 `incomplete / no-real-batch`。本地索引为 `runs/tc02-rollout/` 的 `full-check.log`、`simulation.log` 和 `qemu-arm64.log`。

## A2 固定镜像与 TC-02 正式入口（2026-12-17）

- **部署约定**。首次部署用 `enabled_cases` 只启用 TC-02。其余组保留配置，未启用的仓库和资源不参与本轮判定。未指定清单的旧部署沿用五组。启用不足五组时周级 RC 不参与判定，不能更新发布页。
- **运行方式**。宿主机先校验并下载候选。每组按各自固定的成品镜像 ID 新建容器，模型和候选只读挂载。DSH 的 `download` 任务复核本批文件，安装只读取本地依赖。引擎、CANN、Python、Node 和 DSH 由镜像固定。设备驱动、权重、CA、网关和凭据由部署环境提供。
- **验收边界**。以定时器触发、同一运行 ID 的镜像和 Wheel、两次回答、KV Client 逐层读写、重启后命中本轮 FAKE 对象、资源释放和通知回执为依据。A2 用小鲁班，通知接口确认和 WeLink 实际送达分开核对。蓝区后续更换飞书适配，迁移时核对硬件兼容性，部署步骤见[正式运行说明](nightly.md)。
- **入口核对**。`kvclient-daily.timer` → `kvclient-daily.service` → `nightly.py` → `matrix.py` → `run-a2-docker-daily.sh dsh` → `run-daily.sh` → `run-dsh.mjs` → `cli.mjs run dsh`。候选包流程见 [daily-wheel.json](../workflows/daily-wheel.json)。DSH 缺失、镜像不符或必查证据缺失均计为未完成。
- **离线证据**。Linux x86_64、Docker 29.9.3 通过 129 项 Python、17 项 Node、16 项 Docker 测试。DSH 客户端回环 ID 为 `06b6de05-68b5-481f-8ae6-cf2a7e785e90` 和 `bbe6b560-f3e9-4ac8-bbc6-49434e56ab24`。另用真实 Docker 和 DSH 从批次控制器演练 TC-02，运行 ID `e2486e4b-4dcd-480a-a261-420531018fd3`，模拟写入 4 项、回读 6 项通过。发现并修复精简镜像缺少 `grep -z` 时无法确认引擎进程归属的问题。日志索引在本地 `runs/tc02-rollout/`。演练使用测试包、模拟设备、模型服务、推理和通知回执，未触发生产定时器。
- **上机待办**。在 A2 制作并锁定 ARM64 成品镜像，核对真实 FP8 权重和可独占的 8 张卡。确认可信 HTTPS、对应上游提交的候选包、真实 DSH 模型服务和小鲁班通道后，使用同一服务核对成功、异常、次轮恢复与定时触发。

## A2 单机 GLM 验证（2026-12-17）

- **同事已有的实测**。GLM-5.2 W4A8C8 在 8 张 910B3 上用 TP8 和专家并行跑通推理。vLLM-Ascend v0.30.0 经 Mooncake、KV Client 逐层写入文件型 FAKE，清空本地前缀缓存后读回。实测每卡权重约 46.89 GiB、KV Cache 约 7.85 GiB。原记录使用配套运行包，服务进程未重启。
- **本次实现**。[A2 单机预检](a2-model-probe.md)支持模型独立启动，提供同一版本的配套运行包时还可验证清缓存回读。两次请求分别检查答案，关联本轮写入对象的 Linux 读取事件和当前请求的日志。预检使用独立 Docker 诊断入口，结果不写入每日门禁。
- **当前边界**。TC-03 规划的 GLM-5.3-Flash 逐层模式与[该版本 KV Client 模型规格](https://github.com/ModelEngine-Group/unified-cache-management/blob/5e724b99cc4bdfeafbc208b05eea5b5c44465150/kv_semantics/docs/zh/guide/kv-client-user-guide.md#L339-L358)有冲突。同事的 Flash W4A8 单机 TP4 记录使用 bulk。评审前保留五组原始判据，建议对 Flash 验证 bulk，单独用 GLM-5.2 覆盖逐层。当前候选插件和引擎重启回读待目标机验证。
- **本地验证**。Linux x86_64 上通过 110 项 Python、17 项 Node、16 项 Docker 测试。另在隔离 Docker 中用模拟推理、模拟运行包验证两个入口的启动、请求、文件读取和容器清理。DSH 真实客户端连接模拟网关的主机回环 ID 为 `fe9ffae3-9136-4879-8b85-6fd33520992d`，容器回环 ID 为 `47991d07-a0ba-4285-a521-cc5736e89481`。本地索引在 `runs/a2-probe-check/`。上述结果没有使用 A2 卡。
- **正式调用链**。`kvclient-daily.service` → `nightly.py` → `matrix.py` → `run-a2-docker-daily.sh dsh` → `run-daily.sh` → `run-dsh.mjs` → `cli.mjs run dsh`，候选包任务由 `workflows/daily-wheel.json` 定义。正式环境仍需使用当轮候选包和真实模型服务验收。

## 自动出包与发布门禁（2026-12-15）

- [每日入口](../scripts/daily/nightly.py) 每批锁定一次官方 develop 的提交。[双仓协调](../scripts/daily/delivery.py) 对比两个 Fork 的最新清单。匹配就复用，缺包时可分别触发新版本并限时等待。单仓失败只阻断依赖该仓的组，不用旧包代替。缺少共同源码或 DSH 配置会阻断整批。
- [镜像预检](../scripts/daily/images.py) 支持按摘要拉取缺失镜像，校验 ARM64 镜像 ID、引擎和 Connector 依赖。用例独立进入 Docker＋DSH。单组配置错误、进程退出或报告缺失时，记录失败阶段，继续其他可运行的组。
- 启用五组时，五组全部通过才算当日整批通过。[UCM 周级门禁](../scripts/daily/promotion.py) 单独复核 TC-01、TC-02、TC-05 的决策、断言及同一 Wheel 的 SHA-256。周五开启发布后更新已有预发布页，保留原文件和下载地址。Mooncake 两组失败仍会导致整批未通过。此处不涉及绿区正式发布。
- 联网只读核对时，官方 develop 为 `308b8d22d92d51811575472b106f7c78d48f440f`。实际下载的 [Wheel 0.1.0rc5](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc5) 与[插件 0.1.0rc1](https://github.com/xiaotangyuan528/Mooncake/releases/tag/kvclient-mooncake-0.1.0rc1) 均来自 `551b5d95bb8ed256f8a0932814929b34a5812cd0`。两个 GitHub 预发布页的清单和文件摘要校验通过，但源码与本轮目标不符，均未入选。试算的下一版本为 0.1.0rc6 和 0.1.0rc2，仅在临时克隆中准备，未推送或更新 Release。
- Linux x86_64 通过 92 项 Python、17 项 Node、16 项 Docker 测试。该环境没有 Git，跳过的本地双仓原子推送测试已在开发机单独通过。真实 DSH 客户端使用模拟网关和任务，在 Linux 环境与隔离 Docker 中各完成六次任务决策和一次结束决策。运行 ID 分别为 `b21da87a-e124-44ae-a911-9f4417c44300` 和 `8992289e-f971-4915-b100-343bb5046c88`。本地记录在 `runs/offline-delivery/`，可按[无卡复测](nightly.md#5-无卡复测)重跑。
- 五组联调使用模拟设备与模拟 GitHub 接口。两个 Fork 的真实写入和自动触发、目标机上的五组 DSH 推理与缓存验证、周级 RC 实际更新均待验收。开关和宿主机凭据见[部署说明](nightly.md#2-首次安装)。

## 框架和首批场景复核（2026-12-14）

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

## 双仓出包和下载（2026-12-14）

两条独立的 ARM64 构建流水线均使用官方 develop 提交 `551b5d95bb8ed256f8a0932814929b34a5812cd0`。UCM Fork [构建 49234588305](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/49234588305) 发布 Wheel 0.1.0rc5。Mooncake Fork [构建 49234580879](https://github.com/xiaotangyuan528/Mooncake/actions/runs/49234580879) 使用 nrj868/Mooncake 提交 `80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c` 的接口头文件，发布插件 0.1.0rc1。两个版本都是 FAKE 预发布包。

联网复测曾出现读取包文件超时，已补充限次重试和断流测试，随后双仓实际下载再次通过。使用 Windows 本地 Python 从两个 Release 实际下载，验证清单、版本、源码提交和 SHA-256，检查 Wheel 内容及插件解包、ELF 架构和四个动态库。未在本机执行 ARM64 插件加载或推理。后续在目标镜像验证插件 ABI、Master 连通性、写入和重启回读。正式入口仍为 Docker 加 DSH，定时运行待部署。见 [双仓候选包](daily-runtime.md#双仓候选包)。

## 首批用例的真机进度

TC-02 在 A2 Docker 的候选包运行 `ab85cf3a-a54b-4b3b-9e34-528c7bdb6a15` 已完成下载和安装，服务启动未通过。单独 FP8 推理预检通过，尚无这组端到端回读通过的证据。其余四组已做离线模拟，仍需目标环境验证。参见[用例与证据要求](daily-additional-cases.md)。
