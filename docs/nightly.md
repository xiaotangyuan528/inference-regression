# KV Client 每日看护部署

## 运行边界

Linux ARM64 宿主机安装 Python 3.10+、Git、Docker、systemd、Ascend 驱动和 npu-smi。主机与容器均需访问候选仓库，容器还需要 DSH 模型服务、Node、npm、pip 等依赖源或已有的工具缓存。主机安装目录为 /opt/inference-regression，使用独立 Git 克隆。不要把凭据写入仓库或镜像。

每天由 systemd 启动 nightly.py。宿主机锁定一次候选清单，matrix.py 按编号依次启动独立 Docker。每组通过 run-a2-docker-daily.sh dsh → run-daily.sh → run-dsh.mjs 进入 daily-wheel.json。实际下载、安装、启动、写入、重启和回读由 DSH 逐步提出动作，框架校验。任何一组的失败都会影响整批状态，独立用例继续运行。调度与发布分开，批次通过不会自动发版。

## 1. 镜像和资源

| 镜像别名 | 使用场景 | 依赖与待验证项 |
|---|---|---|
| vllm | TC-01、TC-02、TC-03 | vLLM、vllm-ascend、torch_npu。TC-03 另需 Mooncake Store，TC-02 默认使用已做基础推理的 FP8 权重配置 |
| sglang | TC-04、TC-05 | SGLang、torch_npu。TC-04 需 Mooncake Store。TC-05 需要支持动态 External Linker 和 GLM-5.3，rc5 中的补丁映射覆盖 0.5.20 至 0.5.22，须核对实际版本 |

两种基础镜像都使用 ARM64、CPython 3.12、可用 CANN、PyYAML、pip、venv 与常用命令行工具。先以已验证的模型专用基础镜像为输入。若同一引擎的版本要求冲突，可在 images 增加别名，按用例独立引用。模型从宿主机只读挂载，候选包由任务安装。

Mooncake 组还需基础镜像已安装 mooncake Python 包和构建工具。使用仓库中的 Dockerfile 为两个引擎分别构建含 Store 的镜像。以下命令在仓库根目录运行，ENGINE_IMAGE 应指向已确认的基础镜像，OUTPUT_IMAGE 为本地目标镜像名。

```bash
docker build --build-arg ENGINE_IMAGE="${ENGINE_IMAGE:?}" -t "${OUTPUT_IMAGE:?}" docker/mooncake
docker image inspect "$OUTPUT_IMAGE" --format '{{.Id}} {{.Architecture}} {{json .Config.Labels}}'
```

固定镜像完整 sha256 ID。Mooncake 镜像标签 kvclient.mooncake.commit、实际 Store 标记文件、nightly.json 中的 mooncake_sha、插件清单必须相符。升级时同步更新镜像与配置。当前镜像方案未在目标机验收。

### 预装编排工具

为避免每晚从外部仓库安装工具，可在已具备引擎、CANN 与构建依赖的 ARM64 基础镜像上运行下面的构建入口。将 ENGINE_IMAGE 设为仓库地址加 `@sha256:` 和完整摘要，OUTPUT_IMAGE 指向新的本地镜像名。脚本只把 Dockerfile 和工具安装脚本发给 Docker。

```bash
bash scripts/build-daily-image.sh
```

该入口固定 Node 24.22.3、DSH 0.2.2-rc.1 和 wrapt 1.17.2。构建后在无外网容器内运行 DSH 回环，成功后输出镜像 ID。对 Mooncake 可先打好工具层，再用该本地镜像作为 Store 构建的基础。运行时优先使用镜像内的工具，已预置的 wrapt 从本地安装。未预装的旧镜像仍支持宿主机工具缓存和首次恢复。该 ARM64 构建流程尚未在目标镜像实测。

### 固定或自动拉取镜像

默认配置只接受本地完整镜像 ID。需要在新机器自动拉取时，可把 images 下的单个值改成下面的结构。将占位符替换为实际值，id 使用本地 Docker 镜像 ID，source 使用注册表中的仓库摘要，两者要分别获取。

```json
{
  "id": "sha256:<本地镜像的64位十六进制ID>",
  "source": "registry.example.org/team/engine@sha256:<注册表的64位十六进制摘要>"
}
```

预检和正式运行都会先检查本地镜像。仅当本地明确缺少该镜像且已配置 source 时才拉取，拉取后校验架构和本地 ID。Docker 守护进程和登录账户分别负责仓库 CA 与认证。模型权重仍从已有目录挂载，预检只检查文件和索引。

## 2. 首次安装

在专用主机以有权限的账户执行。安装脚本会更新本项目 systemd 单元，保留已有配置，不自动开启调度。

```bash
cd /opt/inference-regression
bash deploy/daily/setup.sh
```

编辑 /etc/ucm-daily 下的三个文件。

| 文件 | 需要填写 |
|---|---|
| nightly.json | 两类镜像 ID、模型实际路径、分配的物理卡号。defaults 可在每个用例覆盖。TC-02 使用八卡，非 FP8 昇腾量化权重应按实际情况改为 default。每组单机 TP 等于卡数 |
| daily.env | 填写 UCM_DSH_API_KEY、UCM_DSH_MODEL 和支持 Anthropic 流式协议的 /v1/messages 地址 UCM_DSH_UPSTREAM。按需填写可信 CA、代理、通知接收人和 Token。凭据文件权限 600，使用 systemd EnvironmentFile 语法 |
| mooncake.json | 按引擎和传输网络核对实际地址、协议及正数本地缓冲区。模板用于本机 Master。框架强制将 global_segment_size 设为 0，以便验证 FAKE 回读 |

示例默认值仅用于首次部署规划。八张卡、每卡空闲 50000 MB、报告盘剩余 30 GiB、共享内存 32g、启动等待 2700 秒、每组编排 9000 秒均可配置。预检只使用明确分配的设备，检查健康、空闲进程及 HBM，无法识别输出时阻断。权重索引和分片检查不能证明模型装得下。单组启动等待须小于框架单步 3600 秒限制。整批服务默认超时 20 小时。

## 3. 预检和试运行

已有 Master 时沿用现有服务。单机专用环境可启动下面的可选单元，使用 TC-03 镜像内的 Master，监听 127.0.0.1 的 50051 端口。使用 systemctl stop kvclient-master 可停止该专用服务。不要同时启动两个 Master。

```bash
systemctl enable --now kvclient-master.service
```

通过 systemd 读取相同配置执行预检。预检会读取 Git 标签及发布清单，启动无网络的短时容器检查 Python 依赖，检查 Master TCP、模型、磁盘、端口和设备。预检无模型推理、无 DSH 请求、无消息发送。ready 仅代表这些预检通过。

```bash
systemd-run --wait --pipe --property=EnvironmentFile=/etc/ucm-daily/daily.env /usr/bin/python3 /opt/inference-regression/scripts/daily/nightly.py /etc/ucm-daily/nightly.json --check
```

首次完整执行与定时使用同一服务。先核对报告，验证异常通知、资源释放及次轮恢复，再开启定时器。

```bash
systemctl start --no-block kvclient-daily.service
journalctl -fu kvclient-daily.service
```

```bash
systemctl enable --now kvclient-daily.timer
systemctl list-timers kvclient-daily.timer
```

示例按宿主机本地时间每天 01:00 触发，错过不补跑，防止白天抢占算力。可按独占窗口调整 OnCalendar。关闭调度使用 systemctl disable --now kvclient-daily.timer。只验证某组或复现指定版本时使用[固定版本入口](daily-additional-cases.md)，不计为五组通过。

## 4. 选包与异常处理

- 按三个数字版本段和 rc 序号降序选择 UCM Fork 最新候选 Wheel，寻找同一 source_sha、同一 Mooncake 接口提交的最高版本插件。标签已建但清单缺失、格式无效或没有匹配插件时阻断。不会自动退回旧 Wheel。当前仓库地址在 scripts/daily/releases.py。
- 选包后锁定清单 SHA-256。各组下载前重新核对清单，再校验包内容、源码提交及文件 SHA-256。正式运行要求可信 HTTPS。该机制识别批次内制品变更，不能替代发布方签名。
- 清单和包文件使用同一下载逻辑。读取超时、连接中断、响应短于声明长度、部分临时 HTTP 错误最多尝试三次。每次从头读取原地址，常规等待 2 秒和 4 秒。证书错误、404、版本及校验值不符直接阻断。
- 批量入口只发一份汇总，默认失败通知。UCM_NOTIFY_WHEN 支持 always、failure、off。通知回执见批次 notification.json，送达未知不自动重发。缺凭据在汇总中提示。异常时看阶段、用例报告和 decision 日志。
- 批次报告为 `UCM_DAILY_ARCHIVE/batch.*/summary.json`，内含制品版本、摘要、每组状态、阶段、运行 ID 与证据路径。0 为通过，1 为业务失败，2 为未完成，3 为编排违规。未生成报告或状态异常不得放行。
- 每组按清单摘要、用例 ID、运行 ID、退出码核对本轮结果。成功还要核对任务和决策的顺序、结束动作、清理状态及写入和回读的必查项。缺少决策记录时，即使进程退出码为 0 也会阻断。出现编排异常时检查 decision 日志与 gateway 下的 proxy.jsonl。报告中只提取错误类别。
- 主机重启或进程被强制结束后，运行 `python3 scripts/daily/audit.py "$UCM_DAILY_ARCHIVE"` 查看未收尾的批次和会话，可能包含仍在运行的任务。
- 默认保留记录。按需设置 UCM_KEEP_DAYS 正整数，正式运行前仅清理超过保留期、由成功批次索引且运行 ID 与退出码一致的成功会话，保留汇总、异常和未完成记录。启用前另存长期留档的正式发布证据。归档目录须独立且仅供可信任务写入。

## 5. 无卡复测

Linux 下用 Python 3.10+ 和 Node 22+ 运行基础测试。可选项 `--docker` 需要可用 Docker 及已准备的本地 CPU 测试镜像，镜像包含 /bin/sh、awk、sleep 和 python3，默认名为 ucm-cpu-validation:v2，可通过 REGRESSION_IMAGE 指定。可选项 `--dsh` 需要 PATH 中的 dsh 0.2.2-rc.1。一次运行可同时选择两项。

```bash
bash scripts/check-daily-offline.sh --docker --dsh
```

回环测试启动临时本地模型接口，模拟一次响应截断。真实 DSH 客户端通过框架选择任务，六个任务使用测试数据，不读取生产 API Key，不发送通知。输出 OFFLINE_CHECKS_OK 仅代表已选择的离线测试通过。

如果能访问 GitHub，可单独验证自动选包和实际下载。此命令在临时目录校验 Wheel 内容、插件清单、文件摘要和 ELF 架构，不安装模型或加载插件，不会发布版本。默认读取 examples/nightly.json 的 Mooncake 提交，使用 `--config` 可指定部署配置。

```bash
python3 scripts/daily/releases.py --verify
```
