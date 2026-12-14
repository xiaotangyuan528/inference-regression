# A2 Docker 每日看护部署

## 固定运行环境

在 A2 宿主机保存一份部署配置。镜像使用实跑验收过的完整镜像 ID 或仓库摘要，工具使用固定版本并预置到镜像或宿主机工具缓存。记录宿主机驱动、CANN、vLLM-Ascend、Python 和可见设备，以便复现验证。

| 配置 | 作用 |
| --- | --- |
| UCM_DAILY_IMAGE | 固定容器镜像。运行记录包含实际镜像 ID。 |
| UCM_DAILY_CASE、UCM_MODEL | 选择用例及匹配的模型权重。宿主机权重以只读目录挂载。 |
| UCM_TEST_NPU | 分配给任务的物理卡号列表。由宿主机逐卡加锁。 |
| UCM_DAILY_WHEEL_BASE | 指定候选 Wheel 的发布目录，用例运行前下载并校验。 |
| UCM_DAILY_ARCHIVE、HARNESS_TOOLS_ROOT | 宿主机上的报告目录和工具缓存。 |
| UCM_DSH_UPSTREAM、UCM_DSH_MODEL、UCM_DSH_API_KEY | 正式 DSH 模式所用模型网关和非交互凭据。 |
| UCM_CA_BUNDLE | 目标环境所用 CA。启动 Docker 时挂载到容器。 |

同一份兼容镜像可以执行多个用例。每轮新建容器，由用例指定模型、设备和缓存配置。引擎重启在同一轮容器内完成，以便保留缓存供回读。结束后释放容器，报告留在宿主机。

## 入口与调度

五组的手动和定时运行使用[每日批次入口](nightly.md)。以下为指定版本、配置和模型的单组调试命令。

```bash
bash scripts/run-a2-docker-daily.sh dsh
```

Docker 内部通过 `run-daily.sh` 加载 Workflow，由 DSH headless 按状态选择任务，框架校验后执行。候选 Wheel 路径依次下载、安装、启动、写入、重启、回读。独立排障可使用同一宿主机入口的 `script` 参数。

上线前验收 Docker＋DSH 全流程、定时触发、中断后的下一轮恢复及报告留存。TC-02 的候选包已在 A2 Docker 成功下载和安装，正式配置仍需使用匹配的权重完成回读。通知送达按实际环境单独验收。见 [每日运行说明](daily-runtime.md)。
