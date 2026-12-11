# vLLM-Ascend 与 DSH

每日看护统一通过 A2 Docker 宿主机入口 `bash scripts/run-a2-docker-daily.sh dsh` 启动。容器内使用 `run-dsh.mjs` 连接模型网关并调用 DSH headless，每一步任务由框架校验和执行。

部署参数、镜像固定和宿主机归档见 [A2 Docker 每日看护部署](../../docs/daily-dsh-deployment.md)。
