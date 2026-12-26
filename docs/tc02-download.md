# TC-02 在 A5 和 A2 上的安装与运行

已有 A5 双用例或三用例站点升级到四用例时，对本版升级器指定 `--site-plan a5-daily`。详见[正式四用例站点](https://github.com/xiaotangyuan528/inference-regression/blob/tc02-a2-20261226.2/docs/a5-ucm-daily.md#正式四用例站点)。

已有 A5 站点可[追加 DeepSeek，按两组串行执行](https://github.com/xiaotangyuan528/inference-regression/blob/tc02-a2-20261226.2/docs/a5-ucm-daily.md)。本版的升级包和安装器均支持 `--add-case`。在 A5 上运行 `python3 /opt/inference-regression/daily.py status` 可查看当前进度。

## A5 使用当日 Nightly

[MiniMax-M2.7 联调与判定标准](tc02-a5-nightly.md) · [取包规则](nightly-wheel.md)

从本页下载并核对同一份 [install.py](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.2/install.py)。包名里 `a2` 是历史名称，按站点的 `environment` 区分 A2 和 A5。新装和升级二选一。

```bash
# 已安装站点，保留固定镜像、模型、代理、证书和通知
python3 install.py --upgrade --nightly
```

```bash
# 新站点，使用本机已准备的 A5 镜像和权重
python3 install.py --nightly --environment a5 --mode script --notify off --import-https-proxy-if-set
```

两条命令默认都不触发推理。需要单次运行时加 `--run`。要启用北京时间每天 03:00 的任务时，先按[定时部署说明](tc02-a5-nightly.md#从手动联调到每日运行)核对站点和时钟，再执行 `bash /opt/inference-regression/deploy/daily/tc02.sh enable-nightly`。这一步也可在升级时用 `--enable-timer` 明确选择。

首次只核对公开附件时，使用 `python3 install.py --verify-nightly --environment a5`。此操作不需要 NPU。

## A2 使用当日 Nightly

使用下载页中带版本和摘要的 `install.py`。第一条命令会查询公开预发布、下载并核对实际 Wheel，既不安装服务，也不占用 NPU。通过后在新的 A2 宿主机执行第二条命令。站点已安装时按下方升级说明更新，再用 `bash /opt/inference-regression/deploy/daily/tc02.sh settings --nightly --notify off` 切换。

```bash
python3 install.py --verify-nightly
python3 install.py --nightly --environment a2 --image 660ce23a8357 --mode script --notify off --import-https-proxy-if-set --run
```

示例镜像 ID 来自原 A2 宿主机，请核对本机 W8A8 推理镜像。当日无公开 Nightly 时返回未完成。新站点提供北京时间 03:00 的定时器模板，安装后保持未启用。已有站点保留原触发时间。需要企业证书时在两条命令中都加 `--ca-bundle /path/to/company-ca.pem`。A5 可沿用下方固定版本路径。[查看出包检查清单和适用范围](nightly-wheel.md)。

[打开本版下载页](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261226.2) · [框架代码](https://github.com/xiaotangyuan528/inference-regression/tree/tc02-a2-20261226.2) · [候选 Wheel 列表](https://github.com/xiaotangyuan528/unified-cache-management/releases)

**默认启用 TC-02。** 用固定 Docker 镜像和脚本编排，验证 MiniMax-M2.7 W8A8-QuaRot 经 vLLM-Ascend、UCM Connector、KV Client 逐层写入 FAKE，并在引擎重启后回读。[A5 第八轮记录](tc02-a5-trial.md)的十项检查均通过。安装包名称中的 `a2` 是历史文件名，两种环境共用一份部署包。

## A5 首次安装并执行一次

使用 root 登录 Linux ARM64 宿主机。宿主机需要 Python 3.9 及以上、Docker、systemd、Git、npu-smi，已获准共享的 0 至 7 号卡，已有基础镜像 `quay.io/ascend/vllm-ascend:v0.30.0-a5` 和权重 `/home/models/MiniMax-M2.7-w8a8-QuaRot`。安装前用 `--image`、`--model` 或 `--work-root` 可以指定其他本机路径或镜像 ID。默认工作目录为 `/home/kvclient-daily`。

在可正常校验证书的环境执行以下命令。只需预检输入时先运行 `/usr/bin/python3 install.py --environment a5 --check`。

```bash
set -e
base=https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.2
curl -q -fLsS --retry 3 -o install.py "$base/install.py"
curl -q -fLsS --retry 3 -o SHA256SUMS "$base/SHA256SUMS"
grep '  install.py$' SHA256SUMS | sha256sum -c -
/usr/bin/python3 install.py --environment a5 --mode script --notify off --nightly --import-https-proxy-if-set --run
```

- `--run` 在站点安装和预检成功后调用一次 `kvclient-daily.service`。失败即停，保留报告。省略该选项只安装和预检。不会自动开启定时器。
- `--nightly` 选择当日最新公开的 A5 包。无匹配包会停止，不能与固定版本、旧摘要和镜像源混用。想复验历史 rc13 时，使用单次 `python3 /opt/inference-regression/daily.py replay 0.1.0rc13 --case TC-02`，另存报告。
- `--import-https-proxy-if-set` 仅在终端有 HTTPS 代理时写入站点。优先配置可信 CA。公开取包遇到自签名证书时只允许核对已独立确认摘要的当日包，详见[证书和制品校验](tc02-a5-nightly.md#证书和制品校验)。
- 新装 A5 每批按最少空闲显存扣除 8 GiB 计算共享预算。站点的 `UCM_SHARED_HBM_RESERVE_GIB` 控制预留量。计划中的显存比例为上限，批次 `summary.json` 的 `sharedHbm.TC-02` 记录实际值。首次启动与回读重启采用同一批预算。
- 已安装时用 `/usr/bin/python3 /opt/inference-regression/daily.py run` 再跑。用 `daily.py plan` 查看实际选包策略，`daily.py logs --case TC-02 -f` 跟踪日志，`daily.py report --verify` 核对报告。后面三个命令均从安装目录通过 Python 运行。
- 要恢复按上游源码选包，见[站点验收与恢复](#站点验收与恢复)。试跑完成后再决定是否切换。

## 不安装站点的单次试跑

下列脚本复跑固定候选包。验证当日 A5 Nightly 请使用上面的站点入口。

在 A5 或 A2 宿主机的新目录下载 [manual-tc02.sh](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.2/manual-tc02.sh) 和 [SHA256SUMS](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.2/SHA256SUMS)。手动入口与安装器使用同一份归档、同一个框架提交。手动入口默认试跑 rc13。执行前可设置 `TC02_WHEEL_VERSION=0.1.0rc16` 改用 rc16。未固定 Wheel 的站点按上游提交选包，也可通过 `daily.py run --case TC-02 --version 0.1.0rc13` 单次复跑。

```bash
base=https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.2
curl -q -fLsS --retry 3 -o manual-tc02.sh "$base/manual-tc02.sh" &&
curl -q -fLsS --retry 3 -o SHA256SUMS "$base/SHA256SUMS" &&
grep '  manual-tc02.sh$' SHA256SUMS | sha256sum -c - &&
bash manual-tc02.sh a5
```

A2 将末行的 `a5` 改为 `a2`。A5 默认从 `/home/models`、A2 从 `/data/models` 读取 `MiniMax-M2.7-w8a8-QuaRot`。试跑使用脚本编排、共享八卡、关闭通知和发布，不写入站点或定时器。可用 `TC02_TOOLS_ARCHIVE` 指定本版本地归档。旧版包与当前摘要不符时，取消该变量重新下载。证书例外只能在已通过独立渠道核实入口和摘要后用于联调。

## 更新已有站点

A5 已安装北京时间补偿服务的站点若要从 11:10 恢复到 03:00，请先等本次任务结束，再按[排期升级说明](https://github.com/xiaotangyuan528/inference-regression/blob/tc02-a2-20261226.2/docs/beijing-schedule.md)操作。保留原账号、站点、镜像、权重和用例顺序，无需使用下文固定 RC 的选项。

已有版本先核对[可直接升级的提交列表](https://github.com/xiaotangyuan528/inference-regression/blob/tc02-a2-20261226.2/config/upgrade-bases.json)。常规更新用 `python3 install.py --upgrade`。如需同时迁移模型或指定候选版本，再下载 [update-tc02.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.2/update-tc02.pyz)。默认保留模型路径、镜像、服务单元和定时器。要改模型位置可传 `--model`。升级前会校验原版本、站点和模型，服务运行中或工作区有未提交改动时停止。下例用于保留旧候选渠道，会将站点固定到 rc16、关闭通知并调用系统服务一次。只更新框架时，去掉 `--notify off --pin-wheel 0.1.0rc16 --run`。

在 A5 或 A2 宿主机上以 root 执行，将更新包放在代码目录以外。通过可信连接下载并对照本版发布页的 SHA-256。仅检查文件可执行 `/usr/bin/python3 update-tc02.pyz --verify-only`。

```bash
curl -q -fLsS --proto '=https' --proto-redir '=https' --retry 3 -o update-tc02.pyz https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.2/update-tc02.pyz &&
curl -q -fLsS --proto '=https' --proto-redir '=https' --retry 3 -o SHA256SUMS https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.2/SHA256SUMS &&
grep -E '^[0-9a-f]{64}  update-tc02[.]pyz$' SHA256SUMS | sha256sum -c - &&
/usr/bin/python3 update-tc02.pyz --notify off --pin-wheel 0.1.0rc16 --run
```

`--run` 通过正式服务手动运行一轮，服务内预检并只选择一次候选包。省略此参数仅更新代码和显式指定的站点设置。站点使用现有 `nightly.json` 的编排方式。需要使用当前终端代理时加 `--import-https-proxy`。如果现场临时跳过公开取包的证书检查，加 `--insecure-downloads`，升级包只加载已核对的必需制品摘要。仅运行 TC-02 时只需 Wheel。上述设置保存在本站 `/etc/ucm-daily/daily.env`，详见[通知、代理和证书](#已有站点的通知代理和证书)。升级不自动启动定时器。本版新装默认共享 8 张卡，升级沿用原资源策略，详见[共享与已有站点](nightly.md#新装共享与已有站点)。

### 先用已发布的候选包联调

已有站点若要跳过最新版本查询，升级时省略 `--run`，然后单独执行下面一条命令。它使用相同的固定镜像、W8A8 目录和八卡用例，临时选用随包记录的版本和清单摘要，不修改定时器、每日版本策略或发布门禁。

```bash
/usr/bin/python3 /opt/inference-regression/daily.py replay 0.1.0rc16 --case TC-02
```

若权重在其他位置，将 `--model` 改为直接包含 `config.json` 和 `quant_model_description.json` 的实际目录。原 FP8 目录可以保留。只给文件夹改名无法改变量化方式。

### 站点验收与恢复

请在安装目录 `/opt/inference-regression` 下运行。先确认站点时区、编排策略、实际生效的 Wheel 和用例。手工执行 `python3 daily.py run` 与定时器调用同一服务。以下操作均保留站点的通知策略，故障演练单独关闭通知。

| 目的 | 操作 | 如何判断 |
|---|---|---|
| 只复验新包 | `python3 daily.py replay 0.1.0rc16 --case TC-02` | 单次试跑，版本和摘要取自部署包。随后用 `python3 daily.py report --verify` 对照两次回答和缓存证据 |
| 核对最近一次服务 | `python3 daily.py report --verify --service` | `serviceJournal=true` 且 `result=passed` 说明此批报告与服务日志相符。临时试跑后用 `--batch batch.实际批次` 选择原服务批次 |
| 演练中断与恢复 | `python3 daily.py drill` | 无需卡和推理服务。预期得到 `expected-failure-confirmed`。只有下一次同配置的正常服务运行成功且 `localRecovery=confirmed` 才算恢复 |
| 验证定时器 | `systemctl list-timers --all kvclient-daily.timer` | 默认宿主机本地时间 01:00。由运维在获准的运行窗口启用后，等下一次自动执行完再核对 `timerJournal=true`。手动启动、预检或仅有计划时间均不能证明定时触发 |
| 跟随上游 | `bash deploy/daily/tc02.sh settings --follow-latest`，再执行 `python3 daily.py check` | 解除固定版本和摘要，恢复证书校验。使用自有 CA 可在第一条命令末尾加 `--ca-bundle /绝对路径/ca.pem`。无匹配候选包时由出包端准备，站点不回退到旧包 |

若要同时核验定时恢复，演练后让下一次成功来自定时器，期间不要插入其他实际批次。结果中的服务、定时来源和恢复分开判定，缺少对应日志或系统未提供触发字段时保留未确认。上述操作不批准正式发布。

### 手动运行与排障

```bash
cd /opt/inference-regression
/usr/bin/python3 daily.py plan
/usr/bin/python3 daily.py run
```

`run` 和定时器启动同一个服务。已有站点保留其模式、镜像和模型。手动完成可验证执行链路，定时触发需要单独核对。可另开终端查看本批进度。

```bash
cd /opt/inference-regression
/usr/bin/python3 daily.py status
/usr/bin/python3 daily.py logs --case TC-02 -f
/usr/bin/python3 daily.py report
```

若 GitHub API 限流，且已确认 rc13 适配本站，可在服务空闲时用下面的独立命令复跑。它直接下载指定版本，仍执行摘要、镜像、八卡及证据检查。只有为当前 Wheel 设置了可信清单摘要，才能使用站点的公开下载证书例外。

```bash
/usr/bin/python3 /opt/inference-regression/daily.py run --case TC-02 --version 0.1.0rc13
```

若已有对应版本的清单和 Wheel，可将两者放在同一目录，改用 `--local /绝对路径 --manifest-sha256 可信清单摘要` 替换 `--version 0.1.0rc13`。指定用例、版本、本地目录或 `--shared` 都按单次联调处理，不能用于正式验收和 RC 放行。

## 1. A2 首次部署

**宿主机支持 Python 3.9.9。** 服务使用 `/usr/bin/python3`。推理容器使用 CPython 3.12 安装 `cp312` 候选包，宿主机无需安装该 Wheel。已有 3.9.9 的机器请使用本页的安装器及同版部署包，.4 及更早安装器要求 Python 3.10 或以上。

**在 A2 上只需一个入口。** [下载 install.py](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.2/install.py) 到空目录，以 root 进入该目录执行。

```bash
python3 install.py --mode script
```

**沿用之前验证过的 A2 环境时**，可以直接指定基础镜像和模型目录，省去手工查找镜像。安装器会通过 Docker 查询本地镜像，核对 Linux ARM64 架构并解析完整 ID。以下命令和上一条首次安装命令任选一条。

```bash
/usr/bin/python3 install.py --mode script --image 660ce23a8357 --model /data/models/MiniMax-M2.7-w8a8-QuaRot
```

若现场通过终端代理访问 GitHub，首次安装可加 `--import-https-proxy`。代理只保存在本机受限的 `daily.env`。安装器默认校验证书。临时联调有两项独立选项。

| 参数 | 作用范围 |
|---|---|
| `--insecure-downloads` | 对安装器只放宽本次部署包的 HTTPS 检查，仍强制校验安装器内置的包摘要。先通过可信途径核实安装器本身。 |
| `--site-insecure-downloads` | 仅首次安装，给本站公开候选下载配置证书例外及两个随包清单摘要。摘要变化会停止对应仓的任务。已有站点使用更新包的 `--insecure-downloads` 或下文的 settings 命令。 |

接入可信 CA 后用 `bash deploy/daily/tc02.sh settings --verify-downloads` 恢复正常取包。长期跟踪最新候选需要可信下载，固定的清单摘要只匹配对应版本。更新包和安装器均不自动启用定时器。

首次安装可用 `--install-root`、`--site-dir`、`--work-root` 分别指定代码、配置和工作盘。代码与配置使用独立专用目录，默认路径不变。自定义安装后使用实际代码目录运行 `daily.py`，将来升级时向更新包传入相同的 `--install-root`。

| 输入 | 作用 |
|---|---|
| `--image 660ce23a8357` | [曾跑通基础推理的镜像](daily-runtime.md)，提供 vLLM-Ascend 和运行依赖。当前主机没有这个 ID 时，改填已验证的本地基础镜像。 |
| `--model /data/models/MiniMax-M2.7-w8a8-QuaRot` | 权重、分词器及 `config.json` 的宿主机目录。运行时只读挂载到容器的 `/models/daily`。 |
| 用例中的 `variant: w8a8` | 检查 62 层主模型和 `quant_model_description.json`，两次启动均使用 `--quantization ascend --tensor-parallel-size 8 --enable-expert-parallel`。不加载 EAGLE 草稿模型。 |

首次安装默认 `script`，无需模型网关。小鲁班默认关闭，首次安装需要通知时追加 `--notify failure` 或 `--notify always`。本地预演可加 `--notify-channel outbox`，只归档消息且不询问小鲁班凭据。预检显示 `CHECK_RESULT=ready` 后执行手动测试。该命令会实际运行用例并按站点配置发送通知。可以先在另一个终端执行 `journalctl -fu kvclient-daily.service` 查看实时日志。

```bash
/usr/bin/python3 /opt/inference-regression/daily.py run
```

已安装本版后，只需修改 `/etc/ucm-daily/nightly.json` 顶层的 `"mode": "script"` 或 `"mode": "dsh"`。保留同文件的镜像、模型等字段。再执行 `bash /opt/inference-regression/deploy/daily/tc02.sh check`。下一个批次自动读取新配置，不重建镜像，不切换正在运行的任务。旧版需要先升级代码。已部署的配置未填写 mode 时兼容原来的 dsh 行为。切换到 dsh 前按下表补齐网关参数。

脚本只用 Python 标准库。首次调用自动下载并校验固定版本 `tc02-a2-20261226.2`，从包内 Git bundle 还原框架到 `/opt/inference-regression`，沿用原有安装器制作固定 Docker 镜像、填写站点配置、安装服务单元并预检。部署前请备好第 2 节的本机资源。启用通知后才提示输入小鲁班接收人和 Token，只有选择 DSH 才需要模型网关 Key，勿写入命令或仓库。

| 使用场景 | 操作 |
|---|---|
| A2 可直接从 GitHub 下载 | 上述一条命令即可。单连接慢时自动分段下载，支持有限重试 |
| 只能搬运文件 | 在可下载的机器运行 `python3 install.py --download-only`。将生成的整个目录复制到 A2，在该目录运行 `python3 install.py` |
| 已有本版部署包 | 将 `tc02-a2.tar` 与脚本放在同一目录，或使用 `python3 install.py --archive /path/to/tc02-a2.tar`。只检查本地包可用 `--verify-only` |
| 本机信任链需要额外证书 | 使用 `python3 install.py --ca-bundle /path/to/company-ca.pem`。安装时也在站点配置提示中填写 CA 路径，供以后每日任务使用 |
| 仅部署包下载时临时跳过证书检查 | 从可信渠道核对 `install.py` 的摘要后执行 `python3 install.py --insecure-downloads`。安装器仍按内置 SHA-256 校验归档。此参数只管安装器本次下载，服务取包见下文。备用的 `download-tc02.sh` 同时要求 `UCM_DAILY_INSECURE_DOWNLOADS=1` 和独立核对的 `UCM_INSTALL_ARCHIVE_SHA256` |
| 同版复检 | 再次运行 `python3 install.py`。保留已有镜像和配置，不会自动升级其他版本或覆盖本地修改 |

出现 `CHECK_RESULT=ready` 且安装命令退出码为 0 表示预检完成。未自动启用定时器、启动正式推理或发送通知。若预检显示 `release-build-required`，按第 2 节补齐候选包。部署包支持离线搬运，每日选包和正式验收仍需要网络。

### 已有站点的通知、代理和证书

`check`、`manual` 和定时服务读取同一个 `/etc/ucm-daily/daily.env`。切换设置不重建镜像。以下命令在 A2 宿主机的已配置代理终端执行。直连 GitHub 的主机省略 `--import-https-proxy`。

```bash
cd /opt/inference-regression
bash deploy/daily/tc02.sh settings --notify off --import-https-proxy
bash deploy/daily/tc02.sh check
```

| 现象或目标 | 处理方式 |
|---|---|
| 终端能连接，服务报域名解析错误 | `--import-https-proxy` 从终端的 `https_proxy` 或 `HTTPS_PROXY` 读取代理，写入仅 root 可读的站点文件。代理变更后重新导入。核对 `no_proxy` 没有误将 GitHub 设为直连。关闭证书校验不能解决域名解析问题。 |
| A2 不能访问小鲁班 | `--notify off` 跳过凭据、连接检查和发信。已有凭据保留在原站点文件中。`failure` 只通知失败，`always` 每批通知。重新打开前在本站填好接收人和 Token。 |
| HTTPS 报错 19 或 20 | 长期使用在站点文件的 `UCM_CA_BUNDLE` 填写可信 CA 文件绝对路径，并执行 `bash deploy/daily/tc02.sh settings --verify-downloads`。 |
| 只对当前公开候选临时跳过证书校验 | 通过已验证的独立渠道获取清单摘要，按下例设置。`UCM_DAILY_INSECURE_DOWNLOADS=1` 仅用于宿主机公开取包，默认值为 `0`。显式调整取包策略时会从本站 daily.env 移除旧版 GIT_SSL_NO_VERIFY 和 HARNESS_ALLOW_INSECURE_TLS，不改变系统信任和模型服务。 |

**一次性联调示例**。以下摘要对应 UCM 提交 `9ab9777` 的 Wheel `0.1.0rc13` 和插件 `0.1.0rc4`。下方明确指定 rc13 联调，避免错误匹配到后来发布的新包。不要从同一条未校验证书的连接获取用来信任该连接的摘要。

```bash
cd /opt/inference-regression
bash deploy/daily/tc02.sh settings --notify off --import-https-proxy --insecure-downloads --wheel-manifest-sha256 3e095871f4089b182eebcd7d2eec927ddc67435beae69682d60eedfb79223fdf
python3 daily.py check --case TC-02 --version 0.1.0rc13 && python3 daily.py run --case TC-02 --version 0.1.0rc13
```

仅配置 TC-02 时只需要 `UCM_DAILY_WHEEL_MANIFEST_SHA256`。启用 Mooncake 组且临时跳过公开取包证书核对时，另需可信插件清单摘要 `UCM_DAILY_MOONCAKE_MANIFEST_SHA256`。服务核对清单、来源提交和包摘要，容器使用已校验的文件。跳过证书检查时保持 `UCM_AUTO_BUILD=0` 和 `UCM_RC_PUBLISH=0`。该批次保留用例结论，报告标记 `downloadTlsVerified=false`，不计入完整交付验收和 RC 放行。

### 主机检查与修改位置

**首次安装直接运行 `python3 install.py` 即可。** 安装器会自动执行检查。需要提前排查时，先在 A2 上运行 `python3 install.py --check --image 本机基础镜像`，把最后一项换成支持 W8A8 的本机 vLLM-Ascend 基础镜像名称或 ID。已有成品镜像也可用环境变量 `UCM_DAILY_IMAGE` 指定其完整 ID。安装前只在临时目录读取已校验的工具包，`HOST_INPUTS=ready` 表示安装前的本地条件满足。不会把框架写入 /opt、修改 /etc 或构建镜像。

**已经安装同一版本时运行 `python3 install.py --check`。** 安装器复用服务器上的配置，检查固定镜像、实际模型文件和服务网络入口，读取候选清单并生成检查报告。新的模型路径必须写入站点配置。安装参数不会覆盖已有配置。

| 检查项 | 首次安装 | 已安装后修改的位置 |
|---|---|---|
| MiniMax-M2.7 W8A8-QuaRot | 默认检查 `/data/models/MiniMax-M2.7-w8a8-QuaRot`。子目录不存在且根目录含 `config.json` 时检查 `/data/models`。其他布局用 `--model 完整目录` | `/etc/ucm-daily/nightly.json` 中的 `models["MiniMax-M2.7"]`。填直接包含 `config.json` 的宿主机目录 |
| Docker 镜像 | 按提示输入本机 Linux ARM64 基础镜像，或使用 `--image` | 同一文件的 `images.minimax`，填写含 DSH 工具的成品镜像完整 ID |
| 工作目录、报告盘 | 默认 `/data/zsx` 和 `/data/zsx/reports/ucm-daily`。可用 `--work-root 绝对目录` 更换工作根目录 | `/etc/ucm-daily/daily.env` 的 `UCM_DOCKER_WORK_ROOT`、`UCM_DAILY_ARCHIVE`。输出子目录可以新建，需先挂载数据盘 |
| 设备、内存和端口 | 默认检查 0 至 7 号卡、每卡空闲 HBM 至少 58000 MB 且满足引擎预算、报告盘至少 30 GiB 及端口 18081 | `nightly.json` 的 `resources.devices`、`resources.min_free_hbm_mb`、`resources.min_disk_gib` 和 `defaults.port`。缺少驱动或设备节点应恢复宿主机环境 |
| DSH、通知和证书 | 按本机终端提示填写，凭据隐藏输入 | `daily.env` 的 `UCM_NOTIFY_WHEN`、`UCM_DSH_UPSTREAM`、`UCM_DSH_MODEL`、`UCM_DSH_API_KEY`、`UCM_XIAOLUBAN_RECEIVER`、`UCM_XIAOLUBAN_TOKEN`。有专用 CA 时设置 `UCM_CA_BUNDLE` |
| 用例和数据 | 默认 `testcases/kvclient/suite.yaml` 只启用 TC-02 | `nightly.json` 的 `test_root` 与 `suites` 指向套件，`suite.yaml` 的 `enabled_cases` 选择用例。其他四组不要求提前准备 |

例如模型已移动到 `/data/models/MiniMax-M2.7-w8a8-QuaRot`，在现有 `nightly.json` 中只改下面的条目，保留其他模型、镜像和环境字段。

```json
{
  "models": {
    "MiniMax-M2.7": "/data/models/MiniMax-M2.7-w8a8-QuaRot"
  }
}
```

若 `config.json` 就在 `/data/models`，将上面的值改成 `/data/models`。显式配置的目录缺失时不会搜索或替换成另一个模型。旧版站点仍按 `cases.TC-02.model` 读取。

检查会读取模型配置、分词器和权重索引，核对分片非空且可读取，不逐字节比对整个权重。网络检查只验证 TCP 和适用的 TLS 握手，使用通知代理时检查代理入口。密钥有效性、权重能否完整加载、推理、缓存读写和消息送达以正式运行的证据为准。

缺项返回非零退出码。先按终端提示逐项处理，再执行同一命令复检。已生成批次报告时查看终端打印的 `BATCH_REPORT`，公共问题在 `issues`，单组问题在 `cases.TC-02.issues`。不要把凭据贴到群聊或提交到仓库。

### 备用下载方式

**方法一，浏览器下载。** 下载 [tc02-a2.tar](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.2/tc02-a2.tar) 和 [tc02-a2.tar.sha256](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.2/tc02-a2.tar.sha256)，将两个文件放到 A2 的同一个空目录。在该目录以 root 执行下面一行。GitHub 自动生成的 Source code 压缩包缺少离线工具。

```bash
sha256sum -c tc02-a2.tar.sha256 && tar -xf tc02-a2.tar && bash tc02-a2/install-tc02.sh
```

**方法二，A2 能直接下载时。** 在空目录执行下面一行。脚本会新建独立目录，下载并校验上述两个文件，然后调用同一个安装入口。只想取文件时，在末尾加 ` --download-only`。

```bash
curl -q -fLsS --proto '=https' --proto-redir '=https' -o download-tc02.sh https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.2/download-tc02.sh && bash download-tc02.sh
```

首次下载若遇到证书错误，使用站点提供的可信 CA。curl 可通过 `CURL_CA_BUNDLE` 指定文件，下载脚本也支持 `UCM_CA_BUNDLE`。部署时按提示输入 CA 绝对路径，定时服务会按该配置访问 GitHub。

## 2. 在服务器完成首次配置

| 准备项 | 在哪里准备 |
|---|---|
| 主机环境 | Linux ARM64、systemd、Docker、Git、/usr/bin/python3 3.9+、npu-smi、已分配的 8 张 910B3。Git 只从包内的 framework.bundle 创建本地副本。 |
| 镜像与模型 | 使用支持 W8A8 量化的 vLLM-Ascend 基础镜像和 MiniMax-M2.7 W8A8-QuaRot 权重目录。两者均留在服务器上。 |
| 运行依赖 | 包中已带宿主机 PyYAML 6.0.3、ARM64 Node.js 24.22.3、DSH 0.2.2-rc.1 和 wrapt 1.17.2。安装器从本地基础镜像制作固定镜像，记录完整镜像 ID。 |
| 服务与通知 | 选用小鲁班并打开通知时，在服务器输入接收人和 Token。选择 DSH 还须填写 `/v1/messages` 地址、模型名和 Key。配置保存在 `/etc/ucm-daily/daily.env`，权限 0600。 |
| 每日取包 | 宿主机需允许 HTTPS 读取 `api.github.com`、`github.com` 和 Release 下载重定向域名。仅 dsh 模式需要容器访问模型服务，选用小鲁班且启用通知时宿主机需要访问小鲁班。 |

安装位置为 `/opt/inference-regression`。如发现已有不同版本或未提交的改动，安装器会停止并保留原目录。首次安装会进行预检，不会自动启用定时器或发送演练通知。

**只有下载权限就够用。** Nightly 站点按芯片选当日最新公开包，各组共享一次下载和校验。旧候选渠道按官方 develop 提交匹配候选。绿区默认关闭出包和发布权限。若出现 `release-build-required`，请在蓝区生成匹配的新候选，再执行 `bash /opt/inference-regression/deploy/daily/tc02.sh check`。框架无需为新 Wheel 重装。若服务器仅能接收人工搬运的文件，安装包仍可用，但定时服务必须能在线选包才能完成验收。

本版由[套件清单](https://github.com/xiaotangyuan528/inference-regression/blob/tc02-a2-20261226.2/testcases/kvclient/suite.yaml)选择用例。未提供站点清单时，首次安装只启用 TC-02。预览时核对 `enabledCases` 和 `errors`。追加 DeepSeek 后，A5 站点应依次列出 TC-02 和 TC-01，错误列表为空。

```bash
cd /opt/inference-regression
python3 scripts/daily/nightly.py /etc/ucm-daily/nightly.json --plan
```

如已有旧版代码和站点配置，先在停机窗口保留旧目录与站点备份，核对新目录和配置后再切换。旧版 `cases` 仍按原清单执行，切换方式见[启用范围和异常处理](https://github.com/xiaotangyuan528/inference-regression/blob/tc02-a2-20261226.2/docs/nightly.md#启用范围和异常处理)。

## 3. 启动定时验收

Nightly 站点先核对[主机时间、临时配置与站点](tc02-a5-nightly.md#从手动联调到每日运行)，然后启用北京时间 03:00 的每日任务。当前 A5 关闭通知，跳过收件演练。要单独验证异常通知，先配置收件人与 `UCM_NOTIFY_WHEN=always`，再执行 `bash deploy/daily/tc02.sh drill`。该操作会发送真实演练通知。

```bash
cd /opt/inference-regression
bash deploy/daily/tc02.sh check-nightly && bash deploy/daily/tc02.sh enable-nightly
systemctl list-timers kvclient-daily.timer
```

原候选渠道使用宿主机 01:00 模板。该渠道和固定 RC 复验不用于验证 Nightly 定时运行。

Docker 内按站点 mode 选择编排方式。框架检查两次回答、KV Client 逐层读写、重启后外部命中和本轮 FAKE 数据读取，归档后通知。缺少所选模式的必要证据时按未完成处理。

## 4. 核对结果

等正式定时批次结束后，先查看验收报告。手动运行不能代替定时触发证据。

```bash
bash /opt/inference-regression/deploy/daily/tc02.sh report
```

在 WeLink 实际收到异常和成功两条通知后，将下面两个示例替换成消息中各自报告路径中的批次目录名。保留 `batch.` 前缀。

```bash
bash /opt/inference-regression/deploy/daily/tc02.sh report --received batch.异常批次 batch.成功批次
```

以 `tc02-acceptance.json` 为准。部署成功、预检通过和单次推理成功均不能单独证明整条流水线已通过。更多细节见[正式部署说明](https://github.com/xiaotangyuan528/inference-regression/blob/tc02-a2-20261226.2/docs/nightly.md)。
