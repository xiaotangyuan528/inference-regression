# KV Client 每日看护部署

## 运行边界

Linux ARM64 宿主机安装 Python 3.10+、Git、Docker、systemd、Ascend 驱动和 npu-smi。主机与容器均需访问候选仓库，容器还需要 DSH 模型服务、Node、npm、pip 等依赖源或已有的工具缓存。主机安装目录为 /opt/inference-regression，使用独立 Git 克隆。不要把凭据写入仓库或镜像。

每天由 systemd 启动 [nightly.py](../scripts/daily/nightly.py)。宿主机固定官方 develop 的提交，分别协调 Wheel 与插件构建，按用例分配镜像。matrix.py 按编号依次启动独立 Docker。每组通过 run-a2-docker-daily.sh dsh → run-daily.sh → run-dsh.mjs 进入 daily-wheel.json。下载、安装、启动、写入、重启和回读由 DSH 逐步提出动作，框架校验。宿主机核对报告、评估周级 RC 并汇总通知。出包和发布由固定规则控制，DSH 不持有 GitHub 写凭据。

| 场景 | 宿主机行为 | 结果 |
|---|---|---|
| 两仓候选都匹配本轮源码 | 复用同一提交的候选，仍执行五组 | 五组全部通过才能记为整批通过 |
| 仅 Wheel 可用 | 执行 TC-01、02、05 | 整批未完成，UCM 三组独立评估 RC |
| 仅插件可用 | 执行 TC-03、04 | 整批未完成，UCM RC 阻断 |
| 某组镜像、参数或模型不符合要求 | 记录该组失败阶段，继续其他独立用例 | 受影响的 UCM 组会阻断 RC |
| 无法获取官方源码提交 | 不使用历史版本替代 | 整批未完成，禁止发布 |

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

预检和正式运行都会先检查本地镜像。仅当本地明确缺少该镜像且已配置 source 时才拉取，拉取后校验 Linux ARM64 和本地 ID。每批按镜像复用拉取结果，按引擎、Connector 和接口提交分别检查依赖。每组仍重新核对模型、卡、端口和磁盘。Docker 守护进程和登录账户分别负责仓库 CA 与认证。模型权重从已有目录挂载。

配置好镜像后可以单独检查五组镜像及 Mooncake Store 的版本。此命令按配置补拉缺少的镜像，启动断网短容器，不占用 NPU。

```bash
python3 scripts/daily/images.py /etc/ucm-daily/nightly.json
```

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

### GitHub 写入开关

在 `daily.env` 中按阶段开启。两个开关独立，默认为 0。凭据文件只写一行令牌，使用服务账户独占的普通文件，权限 0600，放在 `/etc/ucm-daily` 下。不要放入仓库、镜像、报告目录或模型挂载目录。

| 配置项 | 用途及最小使用范围 |
|---|---|
| `UCM_AUTO_BUILD=1` 和 `UCM_BUILD_TOKEN_FILE=/etc/ucm-daily/github-build.token` | 允许更新两个 Fork 的专用分支和新标签。因固定源码提交会改写工作流的 SHA 字段，构建账户需要目标 Fork 的 Contents 和 Workflows 写权限。参见 [GitHub 仓库内容权限](https://docs.github.com/en/rest/repos/contents#create-or-update-file-contents) |
| `UCM_RC_PUBLISH=1` 和 `UCM_RC_TOKEN_FILE=/etc/ucm-daily/github-release.token` | 允许在周五更新 UCM Fork 已验证的预发布页。仅给 UCM Fork 的 Contents 写权限。参见 [GitHub Release 更新接口](https://docs.github.com/en/rest/releases/releases#update-a-release) |

先在主机执行 `python3 scripts/daily/delivery.py --config /etc/ucm-daily/nightly.json` 预览两仓提交和下一版本。该命令不会推送。第一次联调只开自动构建，保留 RC 只读评估。待正式镜像、三组 UCM 证据和发布权限均核对后再启用周级发布。已按当前提交出包的仓库不需要重复构建。

示例默认值仅用于首次部署规划。八张卡、每卡空闲 50000 MB、报告盘剩余 30 GiB、共享内存 32g、启动等待 2700 秒、每组编排 9000 秒均可配置。预检只使用明确分配的设备，检查健康、空闲进程及 HBM，无法识别输出时阻断。权重索引和分片检查不能证明模型装得下。单组启动等待须小于框架单步 3600 秒限制。整批服务默认超时 20 小时。

## 3. 预检和试运行

已有 Master 时沿用现有服务。单机专用环境可启动下面的可选单元，依次核对 TC-03、TC-04 的镜像，选择第一个匹配接口提交且含 Master 程序的镜像，监听 127.0.0.1 的 50051 端口。使用 systemctl stop kvclient-master 可停止该专用服务。不要同时启动两个 Master。

```bash
systemctl enable --now kvclient-master.service
```

通过 systemd 读取相同配置执行预检。预检读取 Git 标签及发布清单，启动无网络的短时容器检查 Python 依赖，检查 Master TCP、模型、磁盘、端口和设备。即使开启写入开关，`--check` 也不出包、不发布、不推理、不调用 DSH、不发消息。缺少新版本时会记录 `release-build-required`，仍会检查资源。此时确认资源检查无误后，在开启自动构建的正式入口完成第一次出包。`ready` 仅代表预检通过。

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

- 每批只读取一次官方 develop。任意新提交均按新版本处理，运行中合入的变更留到下一批。Mooncake 接口固定为 `nightly.json` 的 `mooncake_sha`，升级时同步更新 Store 镜像。每仓按版本号比较最新标签。源码匹配时复用，否则在自动构建模式下独立递增该仓 rc 序号，首次从 0.1.0rc1 开始。构建账户只更新 [UCM Fork](https://github.com/xiaotangyuan528/unified-cache-management/tree/codex/kvclient-pinned) 和 [Mooncake Fork](https://github.com/xiaotangyuan528/Mooncake/tree/codex/kvclient-plugin) 的专用分支及其标签。
- 两仓并行提交。每仓等待自己这一版的清单，`build_wait_seconds` 默认 3000 秒，每 30 秒轮询。主机在等待期内重启后重跑，会继续等已记录的同一标签。触发失败、等待超时或摘要错配仅阻断相关组。出包关闭时缺包直接报告未完成。共同前提如官方源码不可读、DSH 配置缺失会阻断整批。
- 选包后锁定清单 SHA-256。各组下载前重新核对清单，再校验包内容、源码提交及文件 SHA-256。正式运行要求可信 HTTPS。该机制识别批次内制品变更，不能替代发布方签名。
- 清单和包读取超时、连接中断、响应短于声明长度或临时 HTTP 错误最多尝试三次。出包时清单 404 表示尚未就绪。选包锁定之后，下载出现 404、证书错误、版本或校验值不符会阻断该组。宿主机给容器启动和工具准备预留 600 秒，超时只尝试停止标签与本轮运行 ID 一致的容器。
- 批量入口只发一份汇总，默认失败通知。UCM_NOTIFY_WHEN 支持 always、failure、off。通知回执见批次 notification.json，送达未知不自动重发。缺凭据在汇总中提示。异常时看阶段、用例报告和 decision 日志。
- 批次报告为 `UCM_DAILY_ARCHIVE/batch.*/summary.json`，内含制品版本、摘要、每组状态、阶段、运行 ID 与证据路径。0 为通过，1 为业务失败，2 为未完成，3 为编排违规。未生成报告或状态异常不得放行。
- 每组按清单摘要、用例 ID、运行 ID、退出码核对本轮结果。成功还要核对任务和决策的顺序、结束动作、清理状态及写入和回读的必查项。缺少决策记录时，即使进程退出码为 0 也会阻断。出现编排异常时检查 decision 日志与 gateway 下的 proxy.jsonl。报告中只提取错误类别。
- 主机重启或进程被强制结束后，运行 `python3 scripts/daily/audit.py "$UCM_DAILY_ARCHIVE"` 查看未收尾的批次和会话，可能包含仍在运行的任务。
- 默认保留记录。按需设置 UCM_KEEP_DAYS 正整数，正式运行前仅清理超过保留期、由成功批次索引且运行 ID 与退出码一致的成功会话，保留汇总、异常和未完成记录。启用前另存长期留档的正式发布证据。归档目录须独立且仅供可信任务写入。

### 周级 RC 如何判定

`summary.json` 的 `source` 和 `repositories` 给出目标提交、两仓选包或构建状态。`sameAsPrevious` 比较与上一次正式选包的清单摘要，首次或上次未选中该仓时为 null。`caseStatus` 是五组执行结果，`rc` 单独记录 Wheel 放行结论。命令返回非零时先区分用例失败、批次缺项和发布接口错误。

1. [发布门禁](../scripts/daily/promotion.py) 仅接受配置完整的五组 DSH 批次。复查 TC-01、TC-02、TC-05 的三个独立运行 ID、镜像、模型和缓存模式、逐步决策、写入与回读断言、原始清单和 Wheel 文件摘要。Mooncake 两组独立记录。手动调试、预检、脚本执行、缺证据或混用版本都不能放行。
2. `blocked` 表示缺少合格证据。`eligible` 表示证据齐备，未到周五或未开启发布。判断依据为宿主机批次开始时的本地日期。
3. 周五开启发布时，再读 GitHub 的原预发布页并核对清单和 Wheel 的远端摘要。对同一预发布页更新标题和说明，标为 Weekly RC，保留预发布属性、标签、文件及下载地址。不重新构建，不发布绿区正式版。成功记为 `published`，同一版重复执行记为 `already-published`。
4. 远端摘要缺失、身份不符、接口异常或权限不足时记为 `error`，保留用例结论并告警。公共页面只写固定用例编号和版本摘要，原始日志及机器信息留在主机。

## 5. 无卡复测

Linux 下用 Python 3.10+ 和 Node 22+ 运行基础测试。可选项 `--docker` 需要可用 Docker 及已准备的本地 CPU 测试镜像，镜像包含 /bin/sh、awk、sleep 和 python3，默认名为 ucm-cpu-validation:v2，可通过 REGRESSION_IMAGE 指定。可选项 `--dsh` 需要 PATH 中的 dsh 0.2.2-rc.1。一次运行可同时选择两项。

```bash
bash scripts/check-daily-offline.sh --docker --dsh
```

回环测试启动临时本地模型接口，模拟一次响应截断。真实 DSH 客户端通过框架选择任务，六个任务使用测试数据，不读取生产 API Key，不发送通知。输出 OFFLINE_CHECKS_OK 仅代表已选择的离线测试通过。

如果能访问 GitHub，可单独校验当前已发布的可配对版本。此命令仅做下载诊断，不保证所选版本对应最新 develop。命令在临时目录校验 Wheel 内容、插件清单、文件摘要和 ELF 架构，不安装模型或加载插件，不会发布版本。默认读取 examples/nightly.json 的 Mooncake 提交，使用 `--config` 可指定部署配置。

```bash
python3 scripts/daily/releases.py --verify
```
