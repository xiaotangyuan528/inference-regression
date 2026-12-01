# DSH 每日构建运行手册

## 入口与执行顺序

手动、Docker 定时任务和 Kubernetes CronJob 均调用 `bash scripts/run-daily-dsh.sh`。实际调用链为 `run-daily-dsh.sh → run-daily.sh dsh → run-dsh.mjs → cli.mjs run dsh → dsh headless`。框架校验依赖并执行 DSH 决策。步骤是取源码、构建 Wheel、安装、启动 vLLM、缓存写入、重启、回读。每轮固定 UCM 提交，安装和真机测试核验本轮 Wheel 校验值。

## A2 手动启动

1. 准备 ARM64 环境、兼容的 CANN 和 vLLM-Ascend、Python 和构建依赖、已分配的空闲 NPU、可读模型，以及容器可访问的 Git、依赖源和模型网关。用 `npu-smi info` 确认已分配卡的显存。使用目标环境批准的模型服务。
2. 获取本框架仓库并固定所需版本。尚无 Node/DSH 时运行 `HARNESS_TOOLS_ROOT=/workspace/.dsh-tools bash scripts/restore-pod-tools.sh`，再运行 `source /workspace/.dsh-tools/env.sh`。
3. 设置环境变量并从框架目录手动启动。环境变量中的示例值按实际部署替换，凭据由运行环境注入或从终端输入。

```bash
export UCM_TEST_NPU=1
export UCM_MODEL=/models/Qwen2.5-0.5B-Instruct
export UCM_DAILY_ARCHIVE=/workspace-genet/ucm-daily
export UCM_GIT_URL=https://github.com/ModelEngine-Group/unified-cache-management.git
export UCM_DAILY_SOURCE_REF=refs/heads/develop
export UCM_DSH_UPSTREAM='http://100.100.136.146:50424/v1/messages'
export UCM_DSH_MODEL=dsv4
export UCM_DSH_BIN="$(command -v dsh)"
if [ -z "${UCM_DSH_API_KEY:-}" ]; then
  read -rsp '模型 API Key: ' UCM_DSH_API_KEY </dev/tty
  printf '\n'
fi
export UCM_DSH_API_KEY
GIT_TERMINAL_PROMPT=0 timeout 45s git ls-remote --exit-code "$UCM_GIT_URL" "$UCM_DAILY_SOURCE_REF" &&
bash scripts/run-daily-dsh.sh
```

4. 用输出中的 `DAILY_DSH_RUN`、`RUN_ID` 和 `DSH_GATEWAY_EVIDENCE` 定位证据。检查 `result.json`、`decision-*.json`、步骤日志及 `output/wheel.sha256`。确认为七步通过、整轮 `passed` 和退出码 0。归档目录应持久化。网关证据在框架的 `runs/` 下，目标部署时也需保留。

## 已完成的 A2 Pod 验证

| 场景 | 证据 | 结果 |
| --- | --- | --- |
| 完整成功路径 | `/workspace-genet/ucm-daily/daily-dsh.fhjLPP9U/06c2b5b3-d1ff-4aca-bee2-a2c1fd51888a` | 七步全部通过，整轮 `passed`，退出码 0。 |
| 构建失败注入 | `/workspace-genet/ucm-daily/daily-dsh.bV5ZKbuQ/4a70e492-2e87-4ee8-a1f9-84fa7217feb3` | 本地 Git 测试仓的 `setup.py` 抛出 `UCM_DSH_TEST_INJECTED_BUILD_FAILURE`。DSH 调度 source 和 build，框架阻断后续步骤，整轮 `incomplete`，退出码 2。 |

构建失败场景验证了框架的依赖阻断。DSH 在失败后没有新的决策记录。自主诊断和重试收益见 [DSH 对照验证参考](dsh-comparison-reference.md)。

## 小鲁班通知验收

2026-11-30 19:22（北京时间），在 A2 Pod 手动读取 DSH 每日构建的 `result.json` 并通过小鲁班发送。WeLink 已实际收到消息，显示运行 ID `06c2b5b3-d1ff-4aca-bee2-a2c1fd51888a`、`passed`、退出码 0 和七步结果，与运行报告对应。

A2 Pod 的自动失败通知也已收到 WeLink 回执。缺失分支验收运行 `529a73b2-3fc8-44fd-866e-5c65dc5d3203` 通过 `scripts/check-dsh-notification.sh` 调用每日 DSH 入口。收到的通知显示 `source` 异常、步骤退出码 2、整轮 `incomplete` 和退出码 2。证据路径为 `/workspace-genet/ucm-daily/daily-dsh.PdJi0Wqq/529a73b2-3fc8-44fd-866e-5c65dc5d3203/result.json`。

目标 A2 Docker 的接口可达性及自动送达，以及通知接口本身失败时保留原始任务退出码，仍待验收。

## 目标环境上线前验收

- 固定目标镜像、设备映射、模型和构建输入。离线 A2 需准备可达的源码、Python 与原生依赖镜像，并实测模型网关可达。
- 在目标 Docker 上手动执行并验收一轮。定时器随后调用同一 DSH 入口，实测一次到点触发和一次故障通知。
- 中断一轮并核对进程与设备释放、下一轮可启动、宿主机仍可读取报告及网关日志。用已确认的首批正式用例和通过标准作为日常看护基线。
- Kubernetes 如需启用，另验收 CronJob 调度、Ascend 设备分配和报告持久卷。

以上部署项待目标环境验收。Pod 运行记录作为联调证据。

## 后续 CI/CD 建设

每日功能看护是先落地的链路。后续扩大 CI/CD 建设范围，分蓝区和黄区推进：

- **蓝区**：建设 PR 门禁、自动出包和候选版快验。UCM 与 KV Client 各自维护检查，按改动影响范围触发。候选 Wheel 通过安装、功能及 Mock 接口快验后，连同版本、校验值和报告交接黄区。
- **黄区**：建设正式版本验证与发布放行。使用交接的同一份 Wheel 做真机功能、精度和性能验证。流水线拦截未通过的版本，负责人核对报告后批准发布。

两项均为后续建设计划。
