# KV Client 每日看护部署

A5 现有补偿站点按[正式清单](a5-ucm-daily.md#正式四用例站点)选择 TC-01 → TC-02 → TC-03 → TC-04。前两组使用同一份 A5 Nightly Wheel，TC-03、TC-04 共用固定插件，每组单独启停 Master。

**使用当日 Nightly**　A5 MiniMax-M2.7 见[联合验证说明](tc02-a5-nightly.md)。A2 和 A5 的[选包规则](nightly-wheel.md)独立。首次部署显式使用 `--nightly`，已安装站点通过同版 `install.py --upgrade --nightly` 切换。Nightly 只下载并验证对应环境的当日预发布包，自动补包需另行显式配置，RC 发布保持关闭。

## 多用例站点首次安装

使用包含本次改动的安装器和同版部署包。A2 新站点从[四组模板](../config/a2-site.json)准备本机副本，保留 `mode=script` 和 `execution_order=assigned`。[单镜像安装](#首先在-a2-跑通-tc-02)仍只部署所选的一组。

1. 按[四组绑定表](a2-model-feasibility.md#四组候选配置)在 `images` 中填写各组已验证的完整镜像 ID。也可以填写包含 `id` 和不可变 `source` 的映射。两个 Mooncake 镜像都需要通过 Master 探测。
2. 核对默认权重目录。前三组可在 `models` 中指定绝对路径，TC-04 使用 `checkpoints.deepseek-v41-sglang-w4a8`。
3. 先检查，再安装。此处以 `/data/kvclient/nightly.json` 为例。

```bash
python3 install.py --site /data/kvclient/nightly.json --nightly --check
python3 install.py --site /data/kvclient/nightly.json --nightly --notify off
```

首次安装和启用定时器时都会检查所有启用项。使用 `--site` 时不接受单镜像覆盖参数。

**旧站点扩组**　普通升级保留原站点范围。原 A2 单组站点需先在本机清单补齐镜像和权重绑定，在服务和定时器空闲时执行 `python3 install.py --upgrade --site-plan a2-daily --nightly`。已安装的机型、模式、资源策略和原用例绑定需与目标清单相容。试跑配置不能原地转为正式站点。

显式应用清单时，若现有 `tests` 关闭了必需的功能测试，或已有外部 Master 配置冲突，升级器会保留原配置并指出原因。自定义目录中安装器原样复制、未作为外部 Master 使用的示例文件可保留。已明确选择 Nightly 的清单不能用 `--follow-latest` 切回普通候选。

常规每日运行时，各用例独立检查，一条坏配置不会阻止其他组。操作命令和复跑限制见[每日入口说明](daily-harness-design.md#手工运行和批次查询)。

## 指派、制品与通知

- 站点可使用 [assignments.yaml](../config/examples/assignments.yaml) 统一分配用例和策略，在本机 `nightly.json` 中写明 `environment` 和 `assignments_file`。由各站点服务读取并选出自己的一行。一个站点一个批次只用一种策略。见[指派示例](../testcases/README.md#一份清单指派到不同站点)。
- 已安装的站点从 `daily.py` 或 systemd 进入 [nightly.py](../scripts/daily/nightly.py)。独立手动入口明确单选 TC-02，生成本次配置后进入同一批次控制器。首次安装的 `--case` 会持久化本站选择，临时运行的 `--case` 不影响下一轮。
- 首次安装用 `--notify off` 关闭通知。用 `--notify failure --notify-channel outbox` 只保留失败消息。已有站点用 `bash deploy/daily/tc02.sh settings --notify-channel outbox --notify failure`。切换到小鲁班前请在受限的 `daily.env` 填写所需凭据。只有渠道确认送达才能作为收件证据。
- 默认部署包只为 TC-02 固定 Wheel 摘要。需要同时携带插件清单摘要时，给 [package_tc02.py](../scripts/daily/package_tc02.py) 加 `--include-case TC-03` 或 `--include-case TC-04`。此选项只控制包内可信清单，不改变每日范围。正常 HTTPS 运行按启用用例选择制品。
- 框架部署工具的仓库和版本由 [deployment.json](../config/deployment.json) 的 `repository` 和 `deployment_tag` 指定。变更后运行 `python3 scripts/daily/sync_deployment.py --write`，检查安装器、手动脚本、下载脚本和操作指南，再去掉 `--write` 复核。此命令仅同步本仓库的框架下载入口，独立于 Fork 候选包配置和工作流。

## 站点与公共服务

| 配置 | 默认值和作用 |
|---|---|
| `install.py --install-root`、`--site-dir` | 首次部署分别采用 `/opt/inference-regression` 和 `/etc/ucm-daily`。自定义路径记录在部署目录的 `.daily-deps/layout.json`，后续手动、定时和验收入口共用。已有部署不自动迁移。 |
| `daily.env` 的 `UCM_DOCKER_WORK_ROOT`、`UCM_DAILY_ARCHIVE` | 工作盘和报告盘，首次部署可用 `--work-root` 设置。模型由 `nightly.json` 的 `models` 或 `model_root` 指定。 |
| `UCM_NOTIFY_WHEN`、`UCM_NOTIFY_CHANNEL` | 发送策略可选 off、failure、always。A2 新装默认 off。渠道默认 xiaoluban。用 outbox 可离线核对消息，写入 `outbox.json`，状态为 recorded。它不能满足收件验收。 |
| `UCM_CANDIDATE_MIRROR` | 默认不填写，按 GitHub 最新公开候选选包。可填只读 HTTPS 根地址，需开启证书校验并关闭自动出包与 RC 发布。不得包含凭据、参数或跳转。 |

制品站在根目录提供一次性读取的 `latest.json`。示例字段中的省略值必须换为实际完整摘要。两个制品可以各自使用不同版本，共用同一 KV Client 源码提交。缺少一个制品时，另一组仍能继续。

```json
{
  "source_sha": "40位源码提交号",
  "artifacts": {
    "wheel": {"version": "0.1.0rc10", "manifest_sha256": "64位清单摘要"},
    "mooncake": {"version": "0.1.0rc3", "manifest_sha256": "64位清单摘要"}
  }
}
```

根目录下按 [sources.json](../config/sources.json) 的 `tag_prefix` 和版本组成目录，格式为 `<tag_prefix>-<version>/`。每个目录提供原始发布清单 `wheel-result.json` 或 `mooncake-result.json` 及其 `filename` 指向的文件。Mooncake 还需匹配站点固定的源码版本。来源失败时保留错误，不改用旧包。

批次报告中的 `caseStatus` 表示本批执行结果，`archiveStatus` 表示归档写入与复核结果，`notification.state` 记录投递状态，`serviceExitCode` 供调度器识别整体异常。`daily.py report` 只读展示批次。用 `bash deploy/daily/tc02.sh report` 单独核对定时来源、资源释放、收件和故障恢复等正式验收证据。

## 首先在 A2 跑通 TC-02

**单组联调**可先用 MiniMax-M2.7 W8A8-QuaRot 和 8 张已分配的卡跑 TC-02。该入口和四组清单共用任务与验收代码。A2 当前关闭小鲁班，通知网络恢复后单独核对收件。

| 顺序 | 执行位置 | 具体动作与证据 |
|---|---|---|
| 1. 定时启动 | 宿主机 | `kvclient-daily.timer` 启用后按 Nightly 模板在北京时间 03:00 触发同名 service，旧候选模板为主机时间 01:00。`nightly.py` 获取批次锁，读取 `enabled_cases`。 |
| 2. 选包与下载 | 宿主机 | Nightly 先预检站点资源，再按日期和芯片下载序号最大的当日公开包。缺包时只在定时运行中等待。旧候选渠道按上游提交匹配。核对清单、源码、库文件及 SHA-256。 |
| 3. 准备容器 | 宿主机 | 预检镜像、设备、端口和模型。每组使用固定镜像 ID 新建容器，模型、代码和本批候选只读挂载，写入独立报告目录。 |
| 4. 安装与推理 | 固定 Docker | 按站点 mode 执行 `download → install → start → write → restart → readback`。框架检查依赖。`download` 从本批只读目录复制并复核文件。安装使用本地 Wheel 和镜像内的依赖。 |
| 5. 验收与归档 | 宿主机 | 检查两次回答、KV Client 逐层写入、引擎重启、外部命中、逐层加载完成及本轮 FAKE 对象实际读取。复核镜像 ID、候选包摘要、编排证据、用例报告和清理状态。 |
| 6. 结果通知 | 宿主机 | 批次结束后发送一份汇总，记录通知接口回执。通知策略为 `off` 时仅归档。对照 WeLink 的批次和运行 ID 核对实际送达。 |

新装 A2 从 [站点模板](../examples/nightly.json) 写入 `mode: script`。已有站点未配置该字段时沿用 [全局默认值](../config/nightly.yaml) 的 dsh。手动与定时任务均读取 `/etc/ucm-daily/nightly.json`。只改顶层 mode 即可切换编排策略，禁止因网关故障自动切换。脚本模式不探测 DSH 地址。两种模式共享候选包、容器、任务、业务断言和通知。

[仓库与候选来源](../config/sources.json) 统一管理上游、Fork、出包分支、工作流和标签。Nightly 使用[北京时间定时入口](tc02-a5-nightly.md#从手动联调到每日运行)。原有自定义覆盖项需先人工核对，安装器不会覆盖。

Linux ARM64 宿主机需要 Python 3.9+、Git、Docker、systemd、Ascend 驱动和 npu-smi。使用独立 Git 克隆，部署到 `/opt/inference-regression`。宿主机访问 GitHub 和镜像仓库，需要发信时另需访问小鲁班，仅 dsh 模式下容器需访问 DSH 模型服务。正式运行不依赖宿主机的 Node、DSH 或 Python 包缓存。凭据放在受控的宿主机配置中。

### A2 验收操作

**首次部署优先使用 [install.py](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.3/install.py)。** 在 A2 宿主机以 root 运行 `python3 install.py`，按提示提供本地镜像和站点信息。默认在 `/data/models` 下核对 MiniMax-M2.7，改地址见[主机检查与修改位置](tc02-download.md#主机检查与修改位置)。仅转移文件可先在下载机执行 `python3 install.py --download-only`。详见[首次部署](tc02-download.md#1-a2-首次部署)。安装成功后可直接手动运行，开启通知后再进行异常演练和定时验收，无需再解包或运行其他安装器。

如需手动部署，从 [TC-02 下载页](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261226.3) 获取安装包和校验文件，或使用[一行下载命令](tc02-download.md)。绿区只使用 HTTPS 读取官方 develop 提交、候选标签及 Release 文件。Git 只在本地读取包内的 Git bundle。保持 `UCM_AUTO_BUILD=0` 和 `UCM_RC_PUBLISH=0`，不要在绿区配置 GitHub 写入凭据。

在 A2 宿主机上准备一份经过核对的推理基础镜像、MiniMax-M2.7 W8A8-QuaRot 权重、8 张已分配的空闲 910B3。只有 dsh 模式需要可用的模型网关。只在首次部署时配置这些信息。长期运行时宿主机需能校验 GitHub HTTPS 证书。A2 临时取包与服务代理设置见[已有站点的通知、代理和证书](tc02-download.md#已有站点的通知代理和证书)。

**手动安装备选方式**。使用离线移交包时，先在独立目录核对外层文件摘要，再执行下面的命令。输入已验证的基础镜像、权重目录和本机凭据。只在 A2 终端输入凭据。接收人填自己的工号。

```bash
sha256sum -c tc02-a2.tar.sha256 && tar -xf tc02-a2.tar && bash tc02-a2/install-tc02.sh
```

[安装入口](../deploy/daily/install-tc02.sh)核对每个文件、克隆包内的独立 Git 仓库，并检查提交号。已有不同版本或工作区有改动时停止。它调用 `deploy/daily/tc02.sh prepare`，以断网模式制作成品镜像并校验镜像内 DSH，初始化 TC-02 配置，读取本机凭据后执行预检。既有站点配置保持不变。此时定时器尚未启用。

已按下文部署的主机可在 `/opt/inference-regression` 直接执行 `bash deploy/daily/tc02.sh check`。首次预检若显示 `release-build-required`，现有包和上游提交不一致。需要先通过 Fork 工作流生成对应的新候选，或在获得授权后按第 2 节配置自动出包。不要改用旧包。即使工具离线安装，每批仍需从 GitHub 选包并校验。

**异常演练和定时运行**。小鲁班关闭时跳过收件演练，用 `bash deploy/daily/tc02.sh check && bash deploy/daily/tc02.sh manual` 验证业务。完整验收前恢复下载证书校验并配置 `UCM_NOTIFY_WHEN=always` 和通知凭据。需要验证通知时单独执行 `bash deploy/daily/tc02.sh drill`。它单独启动一次受控进程，仅为该进程注入预检异常，关闭写仓与发布。预期在配置阶段阻断并发送一条真实异常通知。观察到 `expected-failure-confirmed` 只表示演练符合预期。不会修改正式环境文件。需要手动调试正常路径时先执行 `bash deploy/daily/tc02.sh manual`，再做异常演练，以便紧随演练的下一批由定时器触发。

```bash
cd /opt/inference-regression
# 仅适用于 Nightly 站点。通知演练和启用定时器分开执行。
bash deploy/daily/tc02.sh check-nightly && bash deploy/daily/tc02.sh enable-nightly
systemctl list-timers kvclient-daily.timer
```

**定时运行完成后**，对照 WeLink 的异常、成功两条消息，读取各自报告路径里的 `batch.……` 目录名。只在实际收到后，用这两个目录名替换下方的示例。接收人确认单独列为人工证据。

```bash
cd /opt/inference-regression
bash deploy/daily/tc02.sh report --received batch.异常批次 batch.成功批次
```

[验收核对程序](../scripts/daily/tc02_acceptance.py)默认核对最近一次正式执行和它之前的异常批次，跳过预检。复查历史记录用 `--batch batch.成功批次`。未提供 `--received` 时可先查看各项状态。只有本次正式定时执行、前次异常及恢复、两次接口回执、人工确认收件和业务证据齐备时，验收结果才为 `passed`。单组通过不触发周级 RC。

| 报告字段 | 核对内容 |
|---|---|
| `timerJournal` | 批次记录的触发单元、时间与同一次服务调用的 journal 记录相符。手动执行、预检以及仅凭启动时间推测的记录均不计入。 |
| `evidenceVerified` | 检查实际 Wheel 文件、源码和摘要，复核镜像与模型配置、任务顺序和编排结束记录、两份业务断言报告。 |
| `resourcesReleased` | 容器退出后按运行 ID 只读检查带标签的容器与 8 张已分配的卡。未能确认空闲时保留待核对状态，不终止其他进程。 |
| `notificationReceipt`、`weLinkConfirmedByOperator` | 分别检查本轮小鲁班回执和人工核实的收件批次。 |
| `recovery` | 上一批异常与本轮共用同一站点配置，失败阶段有记录、异常通知收到，下一次正式定时运行成功。 |

`report` 核对全部通过后，在成功批次目录生成独立的 `tc02-acceptance.json`。原始 `summary.json`、任务日志和通知回执保持不变。

systemd 252 起提供 [TRIGGER_UNIT 等触发信息](https://man7.org/linux/man-pages/man5/systemd.exec.5.html)，这些字段可能缺失。缺失时保留 `timerJournal=false`，结合 `systemctl show kvclient-daily.timer -p LastTriggerUSec` 与 `journalctl -u kvclient-daily.service` 单独核对，不能把手动执行算作定时通过。验收报告输出不含 API Key 或 Token。

### 启用范围和异常处理

- 第 2 版[站点配置](../examples/nightly.json)只保存环境差异。[每日默认配置](../config/nightly.yaml)指定测试根目录和套件，[套件清单](../testcases/kvclient/suite.yaml)在没有站点指派时决定启用范围和顺序。通用套件默认只运行 TC-02，未启用的用例列入 `inactiveCases`，不下载其候选或检查其物理资源。清单为空、编号冲突、找不到启用目录时，整批在联网前停止。
- 兼容旧版带 `cases` 的站点文件。旧版仍按原 `enabled_cases` 执行，缺少该字段时按原五组执行。要切换到套件管理，先备份旧文件，在新版站点模板中按镜像别名填 `images`、按模型名称填 `models`，将物理卡填入 `resources.devices`，并移除旧的 `cases` 和 `enabled_cases`。对照新旧计划后切换。安装器不覆盖已有站点配置。
- 新用例先按[用例指南](../testcases/README.md)验证。已有资源可直接复用。若增加模型或镜像，先准备相应资源，再把已验收编号加入套件清单。每组使用独立容器，同一候选每批只下载一次。某组配置、镜像、服务或断言失败会保留该组结论，其余可运行组继续执行。
- 全部已启用组通过才算本批通过。缺少[发布策略](../config/release.yaml)规定的任一组时，`missingReleaseCases` 列出缺项，`rc.status=not-applicable`。未纳入策略的草稿不影响门禁。缺少公共依赖或无法确定上游提交时，整批未完成。

运行 `python3 scripts/daily/nightly.py --plan` 预览仓库默认计划，或用 `python3 scripts/daily/nightly.py /etc/ucm-daily/nightly.json --plan` 查看站点计划。计划预览不联网、不占卡。实际部署仍需执行下文的资源预检。

## 1. 镜像和资源

A2 四组请使用[四组专用别名和模型目录](a2-model-feasibility.md#四组候选配置)。下表说明没有指定配置集的旧站点。

| 镜像别名 | 使用场景 | 依赖与待验证项 |
|---|---|---|
| minimax | TC-02 | vLLM-Ascend、torch_npu、UCM Connector，MiniMax-M2.7 W8A8-QuaRot，TP8 与专家并行。固定成品镜像仍需上机验证 |
| vllm | TC-01、TC-03 | vLLM、vllm-ascend、torch_npu。TC-03 另需 Mooncake Store |
| sglang | TC-04、TC-05 | SGLang、torch_npu。TC-04 需 Mooncake Store。TC-05 需要支持动态 External Linker 和 GLM-5.3，rc5 中的补丁映射覆盖 0.5.20 至 0.5.22，须核对实际版本 |

两种基础镜像都使用 ARM64、CPython 3.12、可用 CANN、PyYAML、pip、venv 与常用命令行工具。先以已验证的模型专用基础镜像为输入。若同一引擎的版本要求冲突，可在 images 增加别名，按用例独立引用。模型从宿主机只读挂载，候选包由任务安装。

Mooncake 组还需基础镜像已安装 mooncake Python 包和构建工具。使用仓库中的 Dockerfile 为两个引擎分别构建含 Store 的镜像。以下命令在仓库根目录运行，ENGINE_IMAGE 应指向已确认的基础镜像，OUTPUT_IMAGE 为本地目标镜像名。

```bash
docker build --build-arg ENGINE_IMAGE="${ENGINE_IMAGE:?}" -t "${OUTPUT_IMAGE:?}" docker/mooncake
docker image inspect "$OUTPUT_IMAGE" --format '{{.Id}} {{.Architecture}} {{json .Config.Labels}}'
```

固定镜像完整 sha256 ID。Mooncake 镜像标签 kvclient.mooncake.commit、实际 Store 标记文件、每日配置中的 mooncake_sha、插件清单必须相符。升级时同步更新镜像与配置。当前镜像方案未在目标机验收。

### 一次制作成品镜像

准备包含 CANN、推理引擎和配套依赖的基础镜像。`ENGINE_IMAGE` 接受仓库地址加 `@sha256:` 和完整摘要，或本机已核对的完整 `sha256:` 镜像 ID。脚本为本地基础镜像设置按 ID 命名的专用标签，并在构建后检查层继承关系。给 `OUTPUT_IMAGE` 指定一个新的本地名称。

常规构建要求 ARM64 构建机能通过可信 HTTPS 获取依赖。已有移交包时可设置 `UCM_DAILY_TOOLS_DIR` 指向包内 `tools` 并使用本地基础镜像。脚本会核对 Node、ARM64 DSH 依赖归档和 wrapt 的 SHA-256，再使用[离线 Dockerfile](../docker/daily/Dockerfile.offline)构建。只发送 Dockerfile、工具检查脚本和三个经过校验的输入文件。生产镜像固定后，每轮都直接复用该镜像。

```bash
cd /opt/inference-regression
export ENGINE_IMAGE='sha256:<已核实的基础镜像完整ID，替换尖括号内容>'
export OUTPUT_IMAGE='kvclient-daily-minimax:w8a8-tp8'
bash scripts/build-daily-image.sh
```

成品镜像内固定 Node 24.22.3、DSH 0.2.2-rc.1、wrapt 1.17.2。构建后执行断网 DSH 回环，成功时输出 `DAILY_IMAGE=sha256:…`。将这个**成品 ID** 写入部署配置。已完成的裸推理预检只能作为选择基础镜像的依据。

日常运行只允许完整 ID。预检校验 Linux ARM64、镜像标签及镜像内工具，容器再次检查实际二进制路径、版本和离线依赖。任一不匹配即停止，不从宿主机借用工具、不在线安装、不回退到脚本模式。模型只读挂载，Wheel 每批更新，容器结束自动删除。若接口不兼容，需有计划地更新镜像并重新验证。

### 固定或自动拉取镜像

默认配置只接受本地完整镜像 ID。需要在新机器自动拉取时，可把 images 下的单个值改成下面的结构。将占位符替换为实际值，id 使用本地 Docker 镜像 ID，source 使用注册表中的仓库摘要，两者要分别获取。

```json
{
  "id": "sha256:<本地镜像的64位十六进制ID>",
  "source": "registry.example.org/team/engine@sha256:<注册表的64位十六进制摘要>"
}
```

预检和正式运行都会先检查本地镜像。仅当本地明确缺少该镜像且已配置 source 时才拉取，拉取后校验 Linux ARM64 和本地 ID。每批按镜像复用拉取结果，按引擎、Connector 和接口提交分别检查依赖。每组仍重新核对模型、卡、端口和磁盘。Docker 守护进程和登录账户分别负责仓库 CA 与认证。模型权重从已有目录挂载。

配置好镜像后可以单独检查已启用用例的镜像及其依赖。此命令按配置补拉缺少的镜像，启动断网短容器，不占用 NPU。

```bash
python3 scripts/daily/images.py /etc/ucm-daily/nightly.json
```

## 2. 首次安装

首次部署可用成品镜像 ID 和实际模型目录初始化 TC-02。脚本检查镜像、模型类型、W8A8 量化描述和权重分片，安装本项目的 systemd 单元。此步骤不会启动定时器。

```bash
cd /opt/inference-regression
export UCM_DAILY_IMAGE="$(docker image inspect "$OUTPUT_IMAGE" --format '{{.Id}}')"
export UCM_MODEL=/data/models/MiniMax-M2.7-w8a8-QuaRot
bash deploy/daily/setup.sh
```

将示例模型目录换成主机上已有的完整 W8A8-QuaRot 主模型目录。上面的命令接续构建时使用的 `OUTPUT_IMAGE`，需与脚本输出的 `DAILY_IMAGE` 核对。若 `nightly.json` 已存在，带参数的安装会停止，避免覆盖部署。仅更新单元文件时，先取消 `UCM_DAILY_IMAGE` 和 `UCM_MODEL` 环境变量，再执行 `bash deploy/daily/setup.sh`。无参数首次安装仅生成模板。

按实际需要配置 `/etc/ucm-daily` 中的文件。

| 文件 | 需要填写 |
|---|---|
| nightly.json | 新版只指定 `version: 2` 和站点差异，如 `images.minimax` 的完整成品镜像 ID、`models.MiniMax-M2.7` 的实际绝对路径、`resources.devices` 的物理卡列表。TC-02 固定使用 8 卡 TP8 和 MiniMax-M2.7 W8A8-QuaRot 主模型。 |
| daily.env | 仅 dsh 模式需填写 UCM_DSH_API_KEY、UCM_DSH_MODEL 和支持 Anthropic 流式协议的 /v1/messages 地址 UCM_DSH_UPSTREAM。新部署默认 `UCM_NOTIFY_WHEN=off`，启用后填写小鲁班接收人和 Token。收件验收使用 `always`。按需填写可信 CA、代理。凭据文件权限 600，使用 systemd EnvironmentFile 语法 |
| mooncake.json | 仅运行 UCM 用例时无需配置。启用 Mooncake 用例时按引擎和传输网络核对实际地址、协议及正数本地缓冲区。模板用于本机 Master。框架强制将 global_segment_size 设为 0，以便验证 FAKE 回读 |

### GitHub 写入开关

在 `daily.env` 中按阶段开启。两个开关独立，默认为 0。凭据文件只写一行令牌，使用服务账户独占的普通文件，权限 0600，放在 `/etc/ucm-daily` 下。不要放入仓库、镜像、报告目录或模型挂载目录。

| 配置项 | 用途及最小使用范围 |
|---|---|
| `UCM_AUTO_BUILD=1` 和 `UCM_BUILD_TOKEN_FILE=/etc/ucm-daily/github-build.token` | 允许更新两个 Fork 的专用分支和新标签。因固定源码提交会改写工作流的 SHA 字段，构建账户需要目标 Fork 的 Contents 和 Workflows 写权限。参见 [GitHub 仓库内容权限](https://docs.github.com/en/rest/repos/contents#create-or-update-file-contents) |
| `UCM_RC_PUBLISH=1` 和 `UCM_RC_TOKEN_FILE=/etc/ucm-daily/github-release.token` | 允许在周五更新 UCM Fork 已验证的预发布页。仅给 UCM Fork 的 Contents 写权限。参见 [GitHub Release 更新接口](https://docs.github.com/en/rest/releases/releases#update-a-release) |

先在主机执行 `python3 scripts/daily/delivery.py --config /etc/ucm-daily/nightly.json` 预览本批涉及的仓库提交和下一版本。该命令不会推送。第一次联调只开自动构建，保留 RC 只读评估。待正式镜像、三组 UCM 证据和发布权限均核对后再启用周级发布。已按当前提交出包的仓库不需要重复构建。

示例默认值仅用于首次部署规划。八张卡、每卡空闲 50000 MB、报告盘剩余 30 GiB、共享内存 32g、启动等待 2700 秒、每组编排 9000 秒均可配置。预检只使用明确分配的设备，检查健康、空闲进程及 HBM，无法识别输出时阻断。权重索引和分片检查不能证明模型装得下。单组启动等待须小于框架单步 3600 秒限制。整批服务默认超时 20 小时。

## 3. 预检和试运行

**仅运行 UCM 用例时跳过 Mooncake Master 步骤。** 启用 Mooncake 用例后，已有 Master 时沿用现有服务。单机专用环境可启动下面的可选单元，依次核对 TC-03、TC-04 的镜像，选择第一个匹配接口提交且含 Master 程序的镜像，监听 127.0.0.1 的 50051 端口。使用 systemctl stop kvclient-master 可停止该专用服务。不要同时启动两个 Master。

```bash
systemctl enable --now kvclient-master.service
```

通过 systemd 读取实际生效的站点配置。先检查已启用用例的本地输入、设备、磁盘、端口、固定镜像及依赖。连接 Mooncake 的用例单独检查 Master。具备本地条件后，预检只探测所选模式需要的网关和已启用的通知入口，再读取 Git 标签和候选清单。预检不发送推理、认证或通知请求，不出包、不发布。没有匹配候选包时记录 `release-build-required`。

正式定时任务同样在选包前检查本地资源。某一用例不满足条件时，在 `summary.json` 的 `cases.<编号>.issues` 记录逐项修复建议，其他就绪用例继续独立执行。只有就绪用例需要的候选才进入选包和下载。每组启动前复查权重和资源，避免等待期间发生变化。真实服务调用、业务断言和通知回执由实际运行验证。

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

- 每批只读取一次官方 develop。任意新提交均按新版本处理，运行中合入的变更留到下一批。Mooncake 接口固定为每日配置的 `mooncake_sha`，升级时同步更新 Store 镜像。每仓按版本号比较最新标签。源码匹配时复用，否则在自动构建模式下独立递增该仓 rc 序号，首次从 0.1.0rc1 开始。构建账户只更新 [UCM Fork](https://github.com/xiaotangyuan528/unified-cache-management/tree/codex/kvclient-pinned) 和 [Mooncake Fork](https://github.com/xiaotangyuan528/Mooncake/tree/codex/kvclient-plugin) 的专用分支及其标签。
- 同时需要两仓时并行提交。每仓等待自己这一版的清单，`build_wait_seconds` 默认 3000 秒，轮询间隔由 `build_poll_seconds` 指定，默认 30 秒。主机在等待期内重启后重跑，会继续等已记录的同一标签。触发失败、等待超时或摘要错配仅阻断相关组。出包关闭时缺包直接报告未完成。共同前提如官方源码不可读、DSH 配置缺失会阻断整批。
- 宿主机选包后锁定清单 SHA-256，下载到批次临时目录。各容器从只读挂载复制后再次校验。批次退出时清理临时目录，保留每组实际使用的文件和报告。正式运行要求可信 HTTPS。该机制识别批次内制品变更，不能替代发布方签名。
- 清单和包读取超时、连接中断、响应短于声明长度或临时 HTTP 错误最多尝试三次。出包时清单 404 表示尚未就绪。选包锁定之后，下载出现 404、证书错误、版本或校验值不符会阻断该组。宿主机给容器启动和工具准备预留 600 秒，超时只尝试停止标签与本轮运行 ID 一致的容器。
- 批量入口只发一份汇总。部署模板默认 off，历史配置省略该项时仅失败通知。UCM_NOTIFY_WHEN 支持 always、failure、off。通知回执见批次 notification.json，送达未知不自动重发。缺凭据在汇总中提示。异常时看阶段、用例报告和 decision 日志。
- 批次报告为 `UCM_DAILY_ARCHIVE/batch.*/summary.json`，内含制品版本、摘要、每组状态、阶段、运行 ID 与证据路径。0 为通过，1 为业务失败，2 为未完成，3 为编排违规。未生成报告或状态异常不得放行。
- 每组按清单摘要、用例 ID、运行 ID、退出码核对本轮结果。成功时记录 `frameworkCommit`，比对实际镜像、卡号及完整用例配置，包括模型量化、并行度和缓存方式。成功还要核对任务和决策的顺序、结束动作、清理状态及写入和回读的必查项。缺少决策记录时，即使进程退出码为 0 也会阻断。出现编排异常时检查 decision 日志与 gateway 下的 proxy.jsonl。报告中只提取错误类别。
- 主机重启或进程被强制结束后，运行 `python3 scripts/daily/audit.py "$UCM_DAILY_ARCHIVE"` 查看未收尾的批次、会话和通知状态，可能包含仍在运行的任务。
- 默认保留记录。按需设置 UCM_KEEP_DAYS 正整数，正式运行前仅清理超过保留期、由成功批次索引且运行 ID 与退出码一致的成功会话，保留汇总、异常和未完成记录。启用前另存长期留档的正式发布证据。归档目录须独立且仅供可信任务写入。

### 何时算正式跑通

1. 调度器记录显示定时器触发了本轮服务，`journalctl -u kvclient-daily.service` 能定位同一批次的 `BATCH_REPORT`。单次手动启动用于联调，定时验收需有定时器实际触发记录。
2. `summary.json` 中 `mode` 与本站配置一致、`enabledCases=["TC-02"]`、本组 `status=passed`。核对镜像 ID、源码提交、Wheel SHA-256、各步决策、写入和重启回读报告。TC-02 通过不代表其他四组通过。
3. `notification.state=confirmed` 表示小鲁班接口确认。另核对 WeLink 对应运行 ID。接口未确认时保留原 `caseStatus`、`status` 和 `exitCode`，若之前成功，`serviceExitCode` 为 2。通知异常不会把业务断言改判为失败。未知状态先核对再补发。
4. 检查容器退出和设备释放。通过受控异常确认可定位失败阶段、收到异常通知和下一次调度恢复。上面四项都确认后，再处理飞书切换。

### TC-02 启动与异常处理

- 默认执行脚本编排，按 [A2 参数](../environments/profiles/a2/profile.minimax-w8a8-tp8.yaml) 在首次启动和重启使用同一显存比例 0.85。每卡至少 58,000 MB 空闲，正式验收与 RC 放行要求独占。站点可在 `nightly.json` 的 `resources.gpu_memory_utilization` 显式覆盖。比例为引擎预算，预检通过后仍须检查实际 KV 空间。
- `bash deploy/daily/tc02.sh manual` 跟随正式服务日志。服务加载大模型时每分钟输出进度，能识别分片时显示已加载数量。仅出现负值或长时间没有新日志不会提前判失败。明确的缓存分配失败、OOM、量化不匹配、端口占用或工作进程异常会结束等待。
- 在 `summary.json` 查看 `repositories.wheel.downloadSeconds`、`cases.TC-02.stepDurationsSeconds` 及失败时的 `failure`。首次启动和重启分别定位 `output/write-engine.log` 与 `output/readback-engine.log`。发现残留先核对本轮容器与设备，保留原报告。旧版控制器锁可留在原处。

### 新装共享与已有站点

本分支的安装器默认写入 `resources.exclusive=false`。`--site` 提供的显式设置优先，已有站点升级时保留原文件中的资源策略。手动调用站点服务和定时触发都读取同一份 `nightly.json`。共享允许保留已有进程，仍然检查卡数、设备健康、进程表和每卡可用显存。切换独占在站点 `nightly.json` 将 `resources.exclusive` 设为 `true`，并重新生成预检和运行证据。

查看已结束批次时，可执行 `python3 daily.py report --verify --batch batch.实际批次名`。其中 `functionalEvidence` 列出已复核任务、回答、缓存和制品证据的用例，`resourcesReleased` 列出已核实本轮容器删除及进程释放的用例。归档完整也可能记录业务失败，须同时看 `caseStatus`。共享批次不用于正式验收或 RC。旧报告如缺少设备进程快照，按证据不足处理，不补造历史数据。

单独的 [TC-02 临时手动脚本](../deploy/daily/manual-tc02.sh) 默认共享，不修改站点。仅 A5 共享试跑按本轮 HBM 快照自动计算，见 [A5 预算及启动参数](tc02-a5-trial.md)。A2 仍使用原显存预算。共享批次即使业务通过也不能用于正式验收或发布。

### 蓝区迁移

优先搬运同一个 Git 提交、成品镜像和用例配置。可按仓库摘要拉取镜像，也可通过已批准的方式使用 `docker save` 和 `docker load` 搬运同一镜像，导入后核对 `docker image inspect` 的完整 ID。只移交无凭据的配置，凭据与 CA 在目标环境单独提供。保持模型版本、挂载约定和设备分配一致。若硬件或驱动不同，先预检并复跑 TC-02，不能假定 A2 镜像适用于 A3。需要替换镜像时更新对应部署配置，保持用例、Workflow 和定时入口一致。

### 周级 RC 如何判定

`summary.json` 的 `source` 和 `repositories` 给出目标提交、两仓选包或构建状态。`sameAsPrevious` 比较与上一次正式选包的清单摘要，首次或上次未选中该仓时为 null。`caseStatus` 是已启用组的执行结果，`rc` 单独记录 Wheel 放行结论。命令返回非零时先区分用例失败、批次缺项和发布接口错误。

1. [发布门禁](../scripts/daily/promotion.py) 要求 DSH 批次覆盖策略指定的三组 UCM 用例，可额外执行其他用例。复查 TC-01、TC-02、TC-05 的三个独立运行 ID、镜像、模型和缓存模式、逐步决策、写入与回读断言、原始清单和 Wheel 文件摘要。Mooncake 两组独立记录。手动调试、预检、脚本执行、缺证据或混用版本都不能放行。
2. `blocked` 表示缺少合格证据。`eligible` 表示证据齐备，未到周五或未开启发布。判断依据为宿主机批次开始时的本地日期。
3. 周五开启发布时，再读 GitHub 的原预发布页并核对清单和 Wheel 的远端摘要。对同一预发布页更新标题和说明，标为 Weekly RC，保留预发布属性、标签、文件及下载地址。不重新构建，不发布绿区正式版。成功记为 `published`，同一版重复执行记为 `already-published`。
4. 远端摘要缺失、身份不符、接口异常或权限不足时记为 `error`，保留用例结论并告警。公共页面只写必选检查通过结论和版本摘要，原始日志及机器信息留在主机。

## 5. 无卡复测

Linux 下用 Python 3.9+ 和 Node 22+ 运行基础测试。离线安装包已提供 PyYAML 6.0.3。源码开发环境先执行 `python3 -m pip install -r requirements-daily.txt`。可选项 `--docker` 需要可用 Docker 及已准备的本地 CPU 测试镜像，镜像包含 /bin/sh、awk、sleep 和 python3，默认名为 ucm-cpu-validation:v2，可通过 REGRESSION_IMAGE 指定。可选项 `--dsh` 需要 PATH 中的 dsh 0.2.2-rc.1。一次运行可同时选择两项。

```bash
bash scripts/check-daily-offline.sh --docker --dsh
```

回环测试通过临时本地模型接口模拟一次响应截断，真实 DSH 客户端分别执行 TC-02 默认图与临时 TC-06 扩展图。后者增加两次健康检查和一个用例自定义断言。业务执行使用测试数据，不读取生产 API Key，不发送通知。输出 OFFLINE_CHECKS_OK 仅代表已选择的离线测试通过。

如果能访问 GitHub，可单独校验当前已发布的可配对版本。此命令仅做下载诊断，不保证所选版本对应最新 develop。命令在临时目录校验 Wheel 内容、插件清单、文件摘要和 ELF 架构，不安装模型或加载插件，不会发布版本。默认按套件清单的启用范围只校验 Wheel，使用 `--config` 可指定部署配置。

```bash
python3 scripts/daily/releases.py --verify
```
