# 每日构建运行接口

已配置的 Pod 或运行容器中执行 `bash scripts/run-daily.sh`。默认通过模型网关启动 DSH headless。离线对照执行 `bash scripts/run-daily.sh script`。两种模式均读取 `workflows/daily.json`；旧命令继续可用。

A2 宿主机入口为 `bash scripts/run-a2-docker-daily.sh [dsh|script]`。先设置已分配的 `UCM_TEST_NPU`、本机模型目录 `UCM_MODEL`。默认工作盘为 /data/zsx，基础镜像为本地 vllm-ascend:v0.23.0。工作盘挂载到同一绝对路径。多执行器使用同一报告盘及同一个代表物理设备的 UCM_RESOURCE_KEY。宿主机需具备 Docker、Python 3 和可访问的工具与构建依赖，工具缓存可预置到 HARNESS_TOOLS_ROOT。DSH 模式还需模型地址、模型名和 API Key。定时器只调用该入口。

| 调整内容 | 修改位置 |
|---|---|
| 任务顺序、依赖、报告路径 | workflows/daily.json |
| 编排策略 | lib/controller.mjs；模型协议在 lib/dsh.mjs |
| 构建与安装 | tasks/daily/source.sh、build.sh、install.sh |
| 引擎与用例 | tasks/daily/engine.sh、examples/existing-vllm/managed-task.sh 和 probe.mjs |
| 宿主机设备、镜像、挂载 | scripts/run-a2-docker-daily.sh |
| 归档、失败通知与发送渠道 | scripts/daily/finalize.py、notify.py、xiaoluban.py |

每次启动预分配运行 ID。任务在该运行的 output 目录交接源码 SHA、Wheel 和校验文件、安装环境和引擎记录。写入和回读使用同一运行 ID。引擎跨步骤存活，清理前检查进程组的运行归属。各步记录、决策及 result.json 位于会话目录的运行 ID 子目录。daily-result.json 提供模式、异常阶段、退出码、清理结果和产物索引。脚本模式旧的两个子运行合并为一个；test-run-ids.txt 对应这一条真实运行。

配置 UCM_XIAOLUBAN_TOKEN 和 UCM_XIAOLUBAN_RECEIVER 后，失败触发通知。Docker 模式由宿主机发送。notification.json 记录发送状态；业务退出码独立保留。补发命令为 `python3 scripts/daily/notify.py "$session"`。对 sending 或 unknown，先核对实际送达，再按需添加 --retry-unknown。

资源冲突由共享目录中的锁拒绝。若控制进程被强杀，保留原记录，在原 PID 命名空间核对残留资源，使用已有 cli.mjs cleanup 接口并检查 recovery.json。宿主机失电后的外部定时巡检需由部署平台接入。

历史 Pod 回执见 daily-dsh-deployment.md；新版本在目标 A2 上应分别复核运行、清理及 WeLink 送达。

### 任务交接与收尾

`tasks/daily/profile.json` 将步骤映射到执行程序，声明输入、输出和相对路径。只有任务成功且输出存在时才记录交接；下游执行前检查运行 ID、路径及文件是否存在。Wheel 内容仍由 SHA256 校验，业务通过标准仍由断言决定。每轮交接记录位于 output/handoffs。

Docker 宿主机拥有最终归档和通知；容器只回传退出码、工作阶段及核心结果。在 Pod 中直接运行时，由 Pod 内入口负责收尾。DSH 每次决策得到可运行步骤、可读日志和剩余决策数。

通知策略由 UCM_NOTIFY_WHEN 控制。failure 仅通知异常（默认），always 同时通知成功，off 关闭自动发送。显式补发仍按会话检查送达记录。

调度侧可用 `python3 scripts/daily/audit.py "$UCM_DAILY_ARCHIVE"` 列出未收尾的运行，其中也可能有正在执行的任务。该命令只读；释放设备前需核实原控制器及容器状态。

## TC-02 单机 A2 逐层用例

在已获得 8 张空闲 NPU 的 A2 宿主机执行。从实际分配中填写物理卡号，镜像使用已准备好的 vLLM-Ascend MiniMax-M2.7 镜像，模型目录指向完整的 W8A8 QuaRot 权重。环境中先配置 DSH 的模型地址、名称和 API Key。路径和镜像对应当前宿主机。

```bash
cd /data/zsx/code/inference-regression
export UCM_TEST_NPU=0,1,2,3,4,5,6,7
export UCM_DAILY_CASE=TC-02
export UCM_DAILY_SOURCE_REF=refs/heads/main
export UCM_MODEL=/data/models/MiniMax-M2.7-w8a8-QuaRot
: "${UCM_DAILY_IMAGE:?Set the local MiniMax image}"
export UCM_DAILY_IMAGE
bash scripts/run-a2-docker-daily.sh dsh
```

用例配置位于 `tasks/daily/cases/TC-02.json`。容器启动时对卡号去重校验并映射设备，执行入口核对容器内可见卡数与用例 TP。DSH 经 `run-daily.sh` 加载 `workflows/daily.json`，每个步骤仍通过 `tasks/daily/dispatch.sh` 独立执行。未指定用例时继续执行原有每日场景。

归档包含 `case.json`、物理卡号、镜像 ID、Wheel 校验值、两次请求与回答、指标快照及引擎日志。通过要求两次回答分别符合参考答案，逐层写入产生新的 FAKE 文件，重启后外部命中且逐层加载完成。UCM 的阶段指标结合原生 ASU 的 FAKE 路径日志确认缓存来源，需要的指标或日志缺失时记录为未完成。

### Pod 无人值守选卡

由平台为单个 Pod 申请整组 8 张 NPU。Pod 启动后设置 `UCM_DAILY_CASE=TC-02` 和 `UCM_TEST_NPU=auto`，再调用 `bash scripts/run-daily-dsh.sh`。框架校验容器实际可见的卡数，沿用平台配置的设备可见范围。卡数与用例要求不一致时，预检以未完成退出。定时任务还需提前注入模型目录、DSH 网关和凭据。宿主机 Docker 入口继续使用显式物理卡号和逐卡锁。

### 从候选 Release 获取 Wheel

设置 `UCM_DAILY_WHEEL_BASE` 为指定候选 Release 的资产目录，例如
`https://github.com/xiaotangyuan528/unified-cache-management/releases/download/kvclient-ascend-0.1.0rc4`。
入口从该目录读取 `wheel-result.json`，下载其中指定的昇腾 ARM64 Python 3.12 FAKE Wheel，并检查版本、SHA-256 和原生库。报告保留制品清单和源码提交。
Pod 调用 `bash scripts/run-daily-dsh.sh`，独立链路排障可用 `bash scripts/run-daily.sh script`，Docker 入口透传同一个变量。
DSH workflow 的首个独立任务为 `download`，随后按状态调度安装和用例。源码构建入口保持可用。

TC-02 在 Pod 上可直接调用 `bash scripts/run-pod-candidate-tc02.sh RELEASE_ASSET_BASE script` 做独立排障。正式调度用同一入口并选择 `dsh`。

已验证 Fork 出包和 Harness 下载校验。候选 kvclient-ascend-0.1.0rc4 的 Actions 运行 48733738148 已通过，实际下载的 Wheel SHA-256 为 8ffc207b033e1e9754292e76b38f6586ae5b99ffe6fa587d6e4056fd9fba8228，三项原生库检查通过。A2 上安装与 TC-02 回读结果待实际运行确认。

A2 Docker 上的候选 Wheel 联调使用实际模型目录和镜像。对需要额外初始化的镜像可设置 UCM_ASCEND_INIT=1，并通过 UCM_ENGINE_READY_SECONDS 调整每次模型启动等待。Docker 入口将 HCCL_OP_EXPANSION_MODE、HCCL_BUFFSIZE 和 PYTORCH_NPU_ALLOC_CONF 透传给容器。

临时 TLS 例外仅适用于脚本模式的候选 Wheel 联调。设置 UCM_DAILY_INSECURE_DOWNLOADS=1，同时提供由可信渠道取得的 UCM_DAILY_WHEEL_MANIFEST_SHA256。框架会先验证清单，再验证 Wheel。ARM64 Node 和 wrapt 使用各自固定的 SHA-256。默认路径及 DSH 继续使用正常的 TLS 校验。
