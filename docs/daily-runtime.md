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
