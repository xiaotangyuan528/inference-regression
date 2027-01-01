# KV Client Nightly 出包审查与每日看护

**适用范围**　Linux ARM64、CPython 3.12、UCM Connector、KV Client FAKE。通用套件默认启用 TC-02，[A5 正式清单](../config/sites/a5-daily.json)按 TC-01、TC-02、TC-03、TC-04 顺序执行，前两组用 Wheel，后两组用固定 Mooncake 插件。同一批次只取一次对应机型的当日包。

**验证范围**　[A5 旧格式四用例已有正式定时记录](daily-harness-design.md#四用例正式定时结果)。[A2 和 A5 联验](daily-harness-design.md#a2-单机-tc-02-定时实跑与验包)覆盖两天的十包公开下载与 PIN 策略切换。站点可选择[只读查询](#定时服务使用只读账号)或[定时补包](#双机型定时补包)。配置前确认已部署的读取器支持相应版本。

## 十包统一发布的接入条件

[首版十包工作流](https://github.com/xiaotangyuan528/unified-cache-management/tree/40d4b5fa313de21527106e57445c4b66a4ee0421) 已发布真实 Nightly。两种格式共用取包入口，旧站点必须先升级到能读两种格式的看护版本。

| 环节 | 十包规则 |
| --- | --- |
| 构建 | 同一业务日、序号、官方 `develop` 源码提交和工作流提交。A2、A3、A5、CUDA 13.0、CUDA 13.2 各构建 ARM64 和 x86_64 两份。CUDA 13.2 用 CPython 3.14，其他用 3.12。 |
| 发布 | 每个目标独立构建与安装。十组全部通过才将同一草稿公开为预发布。任一失败时整批不发布，其余构建保留结果。公开后匿名下载十份 Wheel 和 `release-manifest.json` 并逐个校验。 |
| 版本 | 首版标签 `kvclient-nightly/daily-develop-YYYYMMDD`，第二版起追加 `-2`、`-3` 等。版本共用 `0.1.0.devYYYYMMDDNNN+develop`，机型与计算平台在发行名中区分。 |
| 选包 | 按北京时间业务日、数字序号核对最新批次。旧批次补跑不会覆盖新批次，最新未编号的失败仍会阻止选包。核对统一清单、十份 Actions 产物记录和附件摘要。A2 取 `a2-arm64-cp312`，A5 取 `a5-arm64-cp312`，均为 `manylinux_2_34_aarch64`。 |
| 缓存和安装 | 宿主机保留完整清单快照，从选中条目还原该目标的 `wheel-result.json` 和 `SHA256SUMS`，与原构建摘要核对。缓存键区分文件名、平台、运行时及摘要。容器仍接收一份 Wheel 和两份校验文件，安装前后均复核。 |
| 失败与重跑 | 每个目标取最后一次构建结果。只剩占号记录或日志时整批停止，禁止改用上次的包。仅重跑发布时保留原构建编号，缺少的附件可以续传。看护检查发布任务和匿名回读步骤均成功。原件过期则重建。 |

[独立工作流](https://github.com/xiaotangyuan528/unified-cache-management/blob/40d4b5fa313de21527106e57445c4b66a4ee0421/.github/workflows/kvclient-wheel.yml)保留 UCM 原有平台配置，在临时构建副本中允许 KV Client 的 A3 和 A5 使用已有 Ascend 实现。该版本 A5 仅对 KV Client 关闭 PIN，A2、A3 保持两侧 PIN 开启。每一份 Wheel 只联合编译一次。仅覆盖 FAKE。

[新版出包规则](https://github.com/xiaotangyuan528/unified-cache-management/blob/a1679398bc06d5cffb4c43f30c0dcbe6bab81313/.github/kvclient/wheel_matrix.py) 对 A2、A3、A5 均保留 UCM PIN，关闭 KV Client PIN。看护按[站点配置](../config/nightly-wheel.json)严格核对所选 v3 目标。只有 A2 旧版工作流 `40d4b5fa313de21527106e57445c4b66a4ee0421` 要求 KV Client PIN 开启。主机核对完整 `workflow_sha` 与 Actions、Release 和标签的对应关系，容器重新校验已锁定的清单。两项开关必须为 JSON 布尔值。v2 校验保持原样。

先更新 A2 看护读取器，再使用新版正式包。旧读取器会拒收关闭 KV Client PIN 的 A2 包。历史包仍可复核，已知旧包在 A2 上出现过 107000。[TC-02 实机记录](daily-harness-design.md#a2-单机-tc-02-定时实跑与验包)来自独立试包，正式验收需使用新 Nightly。

**切换顺序**

1. 先完成[升级前检查](#升级前检查)，再在两个站点部署兼容读取器，分别用下方只读命令核对现有包。v2 期间保留原有分机型补包设置。
2. 在北京时间新业务日切换出包端，确认旧任务已结束且当天未发布过分机型包。即便只发过 A5 或 A2 的旧包，当天也不再发起十包补包。任一旧格式与十包格式同日混发时，两站均停止选包。v3 的 A2、A5 共用一批，建议只由一个站点开启自动补包，另一个站点只等包。回执只在本批去重，两站同时查到缺包时仍可能各提交一次。
3. 对首次真实发布核对十个构建、一个预发布页、十一份附件、匿名回读和两个站点选中的文件。再分别确认真机推理与缓存写入、重启回读。
4. 若 v3 当天确需重建，在出包仓手动运行工作流，选择 `develop`、`target=nightly`、`chip=all`，将 `daily_date` 留空生成新序号。自动补包始终传站点机型和非空业务日。
5. 若回滚，保留历史附件和看护端的双格式读取能力。在未发布联合包的新业务日恢复旧出包入口。已发布过联合包的当天保留原格式，禁止覆盖或交叉补发。

### 升级前检查

- 确认部署的看护版本包含[双格式读取器](../scripts/daily/nightly_wheel.py)和[新出包脚本的固定版本](../scripts/daily/nightly_dispatch.py)。站点的模型、镜像、用例、编排模式和有效令牌可以沿用。v3 的目标运行环境需支持 `cp312-cp312-manylinux_2_34_aarch64`。
- v2、v3 都需要同一份[查询脚本](https://raw.githubusercontent.com/xiaotangyuan528/unified-cache-management/40d4b5fa313de21527106e57445c4b66a4ee0421/.github/kvclient/dispatch_nightly.py)。能匿名访问 GitHub Raw 时会自动读取并校验。已配置令牌文件的站点也可预置到 `UCM_DAILY_GITHUB_TOKEN_FILE` 的同一目录，默认文件名为 `/etc/ucm-daily/dispatch_nightly-40d4b5fa313d.py`。保留旧脚本以便回滚。
- 若站点无法访问 GitHub Raw，可从能访问的机器按上方链接取原始文件，以 LF 原始字节传到站点。在文件所在目录用 root 执行下面的命令。摘要不符时停止，禁止替换或改用旧脚本。纯匿名站点及独立 `install.py --verify-nightly` 仍需访问 GitHub Raw。

```bash
(
  set -eu
  echo 'b8f9fb3ba8b19263295782f3edc55330b4f09c22adccc50392f4c2997ef09d6c  dispatch_nightly.py' | sha256sum -c -
  install -m 0600 -o root -g root dispatch_nightly.py /etc/ucm-daily/dispatch_nightly-40d4b5fa313d.py
)
```

已配置令牌的站点用[正式服务环境验包](#定时服务使用只读账号)，无需重新输入令牌。

## 最短操作路径

从[看护框架下载页](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261226.3)取得 [install.py](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.3/install.py) ，新装与升级共用同一入口。按可信摘要校验后使用。该历史安装包只支持旧格式和 A5 补包。十包联动须使用当前看护源码或包含上述双格式读取器的新版部署包。

### 先验证取包

```bash
python3 install.py --verify-nightly --environment a5
```

独立验包需要 Git 与 Python 3.9 以上，无需模型或 NPU。A2 改用 `--environment a2`。可使用完整检出目录或独立安装器。成功输出 `NIGHTLY_DOWNLOAD=verified`。已登录 GitHub 的工作站可给验包命令加 `--github-user 登录名`，仅用于本次查询。独立验包不会把工作站账号保存到站点。未配置专用凭据的站点使用匿名额度。

### 定时服务使用只读账号

[GitHub 匿名额度](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)按出口 IP 计算。共用代理的站点可单独配置细粒度 Token，使用账号的 REST API 额度。在出包 Fork 的所有者账号下[创建 Token](https://github.com/settings/personal-access-tokens/new)，设置有效期，选择 Only select repositories，仅勾选出包仓 `unified-cache-management`。将 [Contents](https://docs.github.com/en/rest/releases/releases#list-releases) 和 [Actions](https://docs.github.com/en/rest/actions/workflow-runs#get-a-workflow-run) 设为 Read-only，保留默认 Metadata 读取权限。不要复用构建和发布令牌。

升级至支持 `github-read` 的版本后，用 root 在站点宿主机的交互终端执行以下命令。仅在隐藏输入提示出现后粘贴令牌。以下以当前 Fork 所有者为例。

```bash
bash /opt/inference-regression/deploy/daily/tc02.sh github-read xiaotangyuan528
```

命令沿用站点代理和 CA，核对账号并查询出包仓 Release 列表，成功时输出 `NIGHTLY_API=authenticated` 和 `GITHUB_READ=ready`。令牌单独存放在站点目录的 `github-nightly-read.token`，权限为 0600。`daily.env` 只写入 `UCM_DAILY_GITHUB_USER` 和 `UCM_DAILY_GITHUB_TOKEN_FILE`。下次启动服务时生效，不会修改定时器或启动推理。认证仅用于 GitHub API 的账号、Release 列表、标签、工作流运行记录、构建制品元数据和必要的任务明细，附件继续公开下载并校验，Docker 和用例进程均无需令牌。

以下只读命令通过服务配置验证当天 A5 取包。A2 将 `a5` 改为 `a2`。主机时钟偏差导致本机已跨日时，先核对业务日期。

```bash
systemd-run --wait --pipe --quiet -p EnvironmentFile=/etc/ucm-daily/daily.env -p UMask=0077 /usr/bin/python3 -B /opt/inference-regression/scripts/daily/nightly_wheel.py --environment a5
```

轮换时重新执行 `github-read 登录名`。令牌失效、账号不符或无权限时会停止取包。执行 `bash /opt/inference-regression/deploy/daily/tc02.sh github-read --disable` 可恢复匿名查询。此操作保留令牌文件，退役时还应在 GitHub 撤销令牌。

### 双机型定时补包

默认只读。先确认站点已启用 Nightly 且 `nightly.json` 的 `environment` 与机器一致。看护从[目标配置](../config/nightly-wheel.json)读取 A2 或 A5，禁止用空日期或另一机型补包。仅完整定时批次、等包窗口大于零且显式开启 `github-dispatch` 时允许提交。手动执行、验包、预检、指定用例、共享试跑及演练只读。

以下第一条命令可选，将等包窗口设为 5 小时，每 10 分钟查询一次，修改前会备份配置。第二条命令在交互终端隐藏输入专用令牌，配置时只做 GET 检查，不启动推理、不修改定时器。已有 A5 补包授权继续有效。

```bash
bash /opt/inference-regression/deploy/daily/tc02.sh nightly-window 18000 600
bash /opt/inference-regression/deploy/daily/tc02.sh github-dispatch xiaotangyuan528
```

在出包仓所有者账号下[创建专用细粒度令牌](https://github.com/settings/personal-access-tokens/new?name=a5-nightly-dispatch&target_name=xiaotangyuan528&expires_in=90&contents=read&actions=write&variables=read)。选 **Only select repositories**，只勾选 `xiaotangyuan528/unified-cache-management`。使用 [Actions 读写](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event)、[Variables 只读](https://docs.github.com/en/rest/actions/variables#get-a-repository-variable)、Contents 只读、默认 Metadata 只读。Actions 写权限覆盖该仓库的工作流，站点程序限制为一个指定的 Nightly 工作流。若站点只能持有只读凭据，请使用上一节的命令。

看到 `NIGHTLY_API=authenticated`、`NIGHTLY_DISPATCH_CHECK` 和 `GITHUB_DISPATCH=ready` 表示账号与只读检查通过。实际派发才能验证 Actions 写权限。令牌保存在 `/etc/ucm-daily/github-nightly-dispatch.token`，由 root 持有，权限 0600。`daily.env` 只增加账号、令牌文件路径和 `UCM_DAILY_NIGHTLY_DISPATCH=1`。服务每次启动从文件读取，不从控制台读取。令牌失效时任务报告错误，绝不会等待人工输入。到期前再次运行第二条命令轮换，确认新令牌有效后撤销旧令牌。

所有 Nightly 选包都先调用固定版本的 [nightly_status](https://github.com/xiaotangyuan528/unified-cache-management/blob/40d4b5fa313de21527106e57445c4b66a4ee0421/.github/kvclient/dispatch_nightly.py#L871-L908)。[宿主机桥接脚本](../scripts/daily/nightly_dispatch.py)优先读取令牌目录下的同版本文件，缺少时匿名访问 `raw.githubusercontent.com`，执行前按固定 SHA-256 校验。旧脚本不会被加载。配置补包时会保存新脚本，既有站点也可以重新执行配置命令将脚本保存在本地。

十包任务按北京业务日选择已占号的最高批次。旧批次重试只在任务身份、编号与同一 Run 的历史记录一致时按原批次排序。新计划在占号前失败或取消时，若它比已发布批次更新或同时发生，两个站点都暂停取包。后续任务可以使用尚未占用的编号。任务名不能代替制品、发布和回读证据。

| `NIGHTLY_STATUS` | 看护如何处理 |
| --- | --- |
| `ready` | 当日该机型既无构建也无公开包。已授权的正式定时任务会复查仓库、工作流、日期和状态，在同一窗口最多提交一次 |
| `in_progress` | 已有任务，只查询。即使 001 已发布，也要等更新的构建有结论 |
| `already_published` | 最新成功构建与最高编号的发布相符，继续核对 Run、标签和对应格式的全部附件 |
| `failed`、`cancelled` | 不再提交。假如 002 失败，001 只供排查，依赖 Wheel 的用例记为未完成 |
| `unknown`、查询不完整或记录相互矛盾 | 停止选包和补包，检查运行记录、证据是否过期及读取权限。明确的限流和临时网络故障按等待窗口处理 |

[提交前复查](https://github.com/xiaotangyuan528/unified-cache-management/blob/40d4b5fa313de21527106e57445c4b66a4ee0421/.github/kvclient/dispatch_nightly.py#L910-L1016)使用 GitHub 响应时间核对北京时间。批次跨日后保留原业务日，仅允许查询原日的发布。写请求前先在该批目录保存 `unconfirmed`，无回执、重启后读取同一回执或已见在建任务时均禁止重复派发。

| 日志 | 后续动作 |
| --- | --- |
| `NIGHTLY_DISPATCH=in_progress` | 已在构建，等发布 |
| `NIGHTLY_DISPATCH=already_published` | 并发检查期间已发布，立即重新选包 |
| `NIGHTLY_DISPATCH=dispatched` | GitHub 已接受请求，按运行 ID 跟踪，继续等待发包 |
| `NIGHTLY_DISPATCH=unconfirmed` | 写请求结果不明，只继续查包，不重发请求 |
| `NIGHTLY_API_HTTP=403` 或 `429` | 核对数字字段 LIMIT、USED、REMAINING、RESET。RESET 为 UTC 时间戳。不会记录令牌或响应正文 |

批次目录的 `nightly-dispatch.json` 只记录派发检查结果，最终是否通过请查 `summary.json`。执行 `bash /opt/inference-regression/deploy/daily/tc02.sh github-dispatch --disable` 可停止补包并保留账号查询。若还需收回写权限，请换用只读令牌并在 GitHub 撤销旧令牌。

### 验证最近一批是否用了站点令牌

在站点宿主机查正式服务日志。以下命令只保留最近一次 `BATCH_REPORT` 之后的关键行，不请求 GitHub，也不读取令牌文件。

```bash
journalctl -u kvclient-daily.service --no-pager -o cat | awk '
  /^BATCH_REPORT=/ { batch=$0 ORS; next }
  batch && /^(NIGHTLY_QUERY=|NIGHTLY_API=|NIGHTLY_API_HTTP=|NIGHTLY_STATUS=|NIGHTLY_DISPATCH=|NIGHTLY=|Running TC-|RUN_ID=|批次未完成|DAILY_STATUS=)/ { batch=batch $0 ORS }
  END { printf "%s", batch }'
```

核对取包日和批次目录，避免把上一次的认证结果套到本次。没有新批次时先查 `kvclient-beijing-clock.service` 的排期与派发记录。

| 本批日志 | 判断 |
| --- | --- |
| `NIGHTLY_QUERY=… AUTH=configured` | 已配置令牌文件，尚需查看认证结果 |
| `NIGHTLY_API=authenticated` | GitHub 返回的账号与站点配置一致。随后用同一令牌查 Release、标签和构建。LIMIT 和 REMAINING 是核验时的额度上限和剩余次数 |
| `NIGHTLY_QUERY=… AUTH=anonymous` | 未配置令牌文件。账号和文件均未配置时使用匿名查询，配置残缺会报错 |
| 仅有定时器等待、安装检查或下载成功记录 | 无法确认本批使用了哪种身份 |

令牌失效或账号不匹配会停止选包。公开附件单独下载并校验，不携带令牌。不会为验证写权限触发构建。

### 等包窗口

只有正式定时批次会等待。遇到 GitHub API 限流时，使用响应中的 `Retry-After` 或 GitHub 的 `Date` 与 `X-RateLimit-Reset` 计算剩余时间。恢复时间超出等待窗口时，批次记为未完成。身份验证、版本或摘要错误不会触发换包。

先看 `NIGHTLY_QUERY` 的日期、机型和等待秒数。账号用量以 `NIGHTLY_API=authenticated` 的返回值为准。查不到发布记录时，先区分限流、未发布和校验失败。查询限流不能证明需要重新构建。

通用站点默认等待 3,000 秒。[A5 双用例示例](../config/a5-ucm-site.json)设置为 18,000 秒，每 600 秒查一次。已有 Nightly 站点如需采用相同设置，可在宿主机执行以下命令。

```bash
bash /opt/inference-regression/deploy/daily/tc02.sh nightly-window 18000 600
```

命令打印 `WINDOW_BACKUP` 后只更新本站 `nightly.json` 的 `build_wait_seconds` 和 `build_poll_seconds`，重复执行相同设置不会重复备份。恢复原值可用原来的设置重新运行，或在服务空闲时恢复备份。调整等待窗口不会改变现有排期。手动执行和预检不等待发包。

定时选择只认本批开始时的北京时间日期和指定机型。包未发布、发布任务尚在运行、临时网络故障或有明确恢复时间的限流都在同一窗口内重试。认证失败、权限不足、证书或摘要不符直接停止。若窗口结束仍未拿到合格包，依赖这份 Wheel 的用例记为 `incomplete`，不回退旧包。取到当天最高序号并验证后，同批 Wheel 用例共用这一份制品。混合批次的 Mooncake 用例仍可独立执行，详见 [A5 正式四用例](a5-ucm-daily.md#正式四用例站点)。

出包方仍可单独维护 GitHub 定时构建，站点沿用原定时器。手动 Nightly 留空 `daily_date` 会允许另发一版，仅用于明确要求重建的情况。只读站点不需要出包权限。

### A5 新站点与已有站点

首装使用 `python3 install.py --nightly --environment a5 --mode script --notify off --import-https-proxy-if-set --run`。已装站点使用 `python3 install.py --upgrade --nightly --run`。更新沿用现有环境、策略和镜像。使用企业代理时参阅[证书和制品校验](tc02-a5-nightly.md#证书和制品校验)。

### A2 新站点安装并手动触发一次

在权重、基础镜像和设备已就绪的宿主机上使用 root 执行。首次安装默认权重目录为 `/data/models/MiniMax-M2.7-w8a8-QuaRot`。命令中的 `660ce23a8357` 来自此前 A2 的本地基础镜像记录。执行前核对该镜像是否仍存在、支持所选权重且具备兼容的 CANN 运行环境。需要覆盖时用 `--model` 和 `--image` 指定实际路径与本地基础镜像。

```bash
python3 install.py --nightly --environment a2 --image 660ce23a8357 --mode script --notify off --import-https-proxy-if-set --run
```

- 上述命令准备固定镜像，建立站点，预检通过后手动启动 `kvclient-daily.service`。手动触发和定时触发共用服务。仅跑 `--check` 的新机输入检查、站点预检和真实用例执行分别记录。
- 默认共享八卡。TC-02 对 MiniMax-M2.7 W8A8-QuaRot 做逐层写入和重启回读。Script 按 Workflow 顺序执行，不需要 DSH 密钥。DSH 站点由 Agent 逐步选择动作，框架逐步校验。选包、摘要、Docker 挂载和业务验收共用。
- 安装不主动启用定时器。新 Nightly 站点的 `kvclient-daily.timer` 模板使用北京时间 03:00。只有定时触发时等待出包，默认最多等待 3000 秒，每轮轮询间隔至少 300 秒。可在站点配置调整 `build_wait_seconds` 和 `build_poll_seconds`。手动运行、预检和单独验包立即报告缺包。
- 首次运行遇到缺包会保留已有配置。待当天出包完成，执行 `python3 /opt/inference-regression/daily.py run`。不要重复覆盖站点。

### 已有 A2 站点切换

先按[更新已有站点](tc02-download.md#更新已有站点)核对支持的升级基线。旧版用 `python3 install.py --upgrade` 只更新代码，不附加固定版本或启动参数。新版直接执行下面的命令。

```bash
cd /opt/inference-regression
bash deploy/daily/tc02.sh settings --nightly --notify off
python3 daily.py check && python3 daily.py run
```

切换会移除旧候选锁、备用下载源及证书例外，关闭自动补构建和 RC 发布。继续使用原镜像、模型和代理。原定时器维持原状。先用 `bash deploy/daily/tc02.sh check-nightly` 检查时钟和站点。如需切换为北京时间每天 03:00，执行 `bash deploy/daily/tc02.sh enable-nightly`，再核对[触发来源和批次结果](tc02-a5-nightly.md#从手动联调到每日运行)。切回按上游提交选候选包用 `bash deploy/daily/tc02.sh settings --follow-latest`。A5 也可通过[固定版本复验](tc02-download.md)做历史对照，复验结果单独存档。

## 出包逻辑核对表

以下为原分机型包的历史基线。十包分支的差异见[十包统一发布的接入条件](#十包统一发布的接入条件)。

本轮构建取[官方源码](https://github.com/ModelEngine-Group/unified-cache-management/tree/eb325cc539097468a2382c3ffca08f1f578a740c)，执行[个人 Fork 的独立出包 Workflow](https://github.com/xiaotangyuan528/unified-cache-management/blob/d9e83e0c258c59bc5c288a15ba2dfab2577dc70c/.github/workflows/kvclient-wheel.yml)。隔离分支相对其官方基线仅增加一个 Workflow，发布任务仅同步该文件到个人 Fork。

| 检查位置 | 本次核对结论 |
|---|---|
| 官方入口 | 官方 PR 由 `pull-request.yml` 到 `_native-wheel-gate.yml`，评论构建走 `ucm-build-bot.yml`。定时由 `schedule-nightly.yml` 分发给 `release-nightly.yml`，与 `release-tag.yml` 共用 `release-ucm.yml`。这些原生 Wheel 路径汇入 `_build-wheel.yml`。Toolkit、镜像、Chart、清理与 PyPI 逻辑保持原样。 |
| 独立入口和隔离 | 独立 Workflow 复用源码自带的 PEP 517 和 CMake。UCM 的 `setup.py`、CMake、Dockerfile、`version.ini` 和原有发布文件无改动。仓库旧版 RC 工作流不参与 Nightly。 |
| 自动 PR | 面向 `develop`，处理新建、更新、重开和转为可评审。跳过草稿，核对变更文件及重命名前路径，文件列表不完整时保守构建。固定 PR 合并提交，仅交付 Actions Artifact。 |
| 指定 PR 和预览 | 有权人员通过 `/kvclient-build wheel profile=ascend-arm64-cp312` 或手动 `pr-head` 测试 PR 头提交。独立分支受限 push 试包校验差异，仅使用审核基线。手动 `preview` 解析官方分支。以上均不能发布。 |
| Nightly | 北京时间 02:00 或受控手动触发。必须由指定 Fork 默认分支执行。固定本轮解析到的官方 `develop` 源码 SHA，另记 Workflow SHA。任务创建时间换算为北京时间业务日。只有发布开关 `KVCLIENT_NIGHTLY_PUBLISH=true` 且构建通过后才允许发布。 |
| 版本和重跑 | 当日序号为 001 至 999。A2 版本为 `0.1.0.devYYYYMMDDNNN+develop`，首个标签 `kvclient-nightly/develop-YYYYMMDD`。A5 使用 `+develop.a5` 与 `kvclient-nightly/a5-develop-YYYYMMDD`，各自从 001 起。第二个标签追加 `-2`，以此类推。定时目标由 `KVCLIENT_NIGHTLY_CHIP` 选择，未设置时仍为 A2。 |
| 构建环境 | ARM64 runner，固定 CANN 9.1.0 镜像摘要，CPython 3.12，系统 GCC/G++ 11.5.0，保留上游 Release 优化和告警。GCC 14 在官方 `router.cc` 上的报错已独立复现。没有为绕过告警修改业务源码。 |
| 联合编译 | `PLATFORM=ascend`、`UCM_BUILD_CPU_ARCH=arm64`、`UCM_MAJOR_VERSION=1`、`BUILD_UCM_ASU=1`，仅调用一次 `python3.12 -m build --no-isolation --wheel`。根 CMake 以 `add_subdirectory(kv_semantics)` 纳入 KV Client。官方 `setup.py` 默认关闭该适配。只构建 v1，核对生成的 v1 目录与缓存值。 |
| 后端和编译次数 | 仅开启 FAKE。AICPU、AIV 和单测关闭。复核 11 个 `kv_client` 编译单元，`router.cc` 仅编译一次。A2 两侧开启 PIN。A5 保持 UCM PIN，只从 `kv_buffer_runtime` 移除宏，检查实际编译命令和 ELF 导入。独立工具 `kv-test` 随默认目标编译，不进 Wheel。 |
| 五个产物 | `libkv_client.so`、`libkv_transport.so`、`libkv_metrics.so`、`libasustore.so`、`libkv_metrics_ucm_adapter.so`。各目标应仅链接一次、仅安装一次，在 Wheel 的 `ucm/store/asu/` 下各出现一份。构建日志、CMakeCache、编译命令与安装清单互相核对。 |
| Wheel 组装 | 从唯一原始 Wheel 生成独立发行名 `uc-manager-kvclient-fake`。修改发行元数据及对应路径，重建 RECORD。校验名称、版本、ABI、平台、成员摘要、ELF 架构、依赖和路径。原生载荷逐字节保留。执行 `auditwheel show` 检查依赖。 |
| 安装和加载门禁 | 另起干净 ARM64 容器安装最终 Wheel，运行 `pip check`，核对实际导入位置和 ELF 文件。用 `RTLD_NOW` 加载五库，并检查进程中五库和宿主 HAL 的实际路径，拒绝开发桩和模拟器。 |
| 发布权限 | 受信任务单独盘点草稿并发布，具有写权限的任务不执行 PR 代码。构建任务只读。草稿禁止覆盖已有附件，完整校验后设为预发布且不抢占 Latest。匿名下载三份附件复核。PR 产物、正式版和历史 RC 不在每日选包范围。 |

## 看护端如何验收

1. [取包器](../scripts/daily/nightly_wheel.py)按[来源配置](../config/sources.json)和[目标配置](../config/nightly-wheel.json)核对当日最新构建与公开的最大整数序号。核对预发布标志、标签所指提交、出包仓、Workflow 文件、默认分支、事件、构建轮次和最终成功状态。最高编号异常时停止。构建期间上游又有提交，不改变本批已选源码。
2. 原格式核对同一 Release 的 Wheel、`wheel-result.json` 和 `SHA256SUMS`。联合格式核对十个目标和统一清单，只下载本站对应的 Wheel，`candidates.wheel.nightly.release_manifest` 保存完整清单。将 Release 和附件 ID、下载链接、业务日期、构建与发布轮次、源码与 Workflow SHA、文件长度和摘要写入批次 `summary.json`。`candidates.wheel.nightly.publication` 保存选包时的构建和发布证据。`run_attempt` 对应原始构建轮次，`published_attempt` 对应发布轮次，允许只重试发布。`legacy` 表示旧版 Actions 证据，`manifest` 表示产品名另有清单摘要可交叉核对。失败时查看 `repositories.wheel.nightly` 的 `latest_build` 和 `latest_published`。历史归档复核只使用当批快照。主机一次暂存，按只读目录挂载到容器。清单与校验文件在选包和下载阶段都要一致。
   每个目标的构建轮次必须是正整数，与对应 Actions 记录一致且不超过发布轮次。证书例外场景下，选包、暂存和归档复核均按标签核对独立摘要。v2 取 `wheel-result.json` 摘要，v3 取 `release-manifest.json` 摘要。安装始终核对本站清单和 Wheel 的各自摘要。证书例外不得写入可信缓存或用于 RC 放行。
3. [容器下载任务](../tasks/daily/download.py)复查已锁定的暂存内容。[安装任务](../tasks/daily/install.sh)核对实际导入的 UCM、版本和原生库，在 `output/runtime/nightly-install.json` 留证。归档复验重新从 Wheel 提取预期摘要逐项核对。缺证据时不能通过。
4. TC-02 写入检查包含回答正确、无相关错误、KV Client 写入、逐层写入。回读检查包含回答正确、无相关错误、外部命中、KV Client 加载、逐层等待完成、读到本轮写入对象。两轮检查和实际运行记录必须属于同一批次。单有 HTTP 200 或命中率不能证明通过。
5. 用 `python3 /opt/inference-regression/daily.py report --verify` 复核归档。定时验收另查定时器、服务日志、资源释放、故障后恢复和通知回执。手动触发不证明定时执行。共享卡、关闭通知的功能回归与正式验收分开记录。Nightly 渠道没有 RC 写权限。

## 离线复核与公开下载记录

复核于北京时间 2026-12-23。离线复核的出包基线为 [`9b191bc5`](https://github.com/xiaotangyuan528/unified-cache-management/commit/9b191bc58ee82d46c4866fe854189abb37169551)，看护依据为 [`6502427a`](https://github.com/xiaotangyuan528/inference-regression/commit/6502427a5fb2c31dbc98de7a5e50b7a1ef9a61a1)。本节将出包侧测试、独立复核和现场结果分开记录。

| 检查对象 | 结果与边界 |
|---|---|
| 触发与授权 | 出包侧报告 170 项离线测试、48 种 PR 状态组合通过。独立复核了 Workflow 语法、草稿和文件过滤、指定 PR 的权限、分支试包、跳过的依赖、同日占号、重跑及发布失败恢复。GitHub API 返回值由测试提供，出包提交没有真实 Actions run。 |
| 官方源码和工具链 | 从官方 `1e3097a` 取源码，按镜像摘要核对 GCC 11.5.0、CANN 和 CPython 3.12 头文件。CMake 使用 fmt 11.2.0、spdlog 1.15.3、zlib 1.3.1、pybind11 3.0.1 的构建规则交叉生成计划。系统库查找使用本地占位，编译检查使用镜像内真实头文件。 |
| 编译次数 | 146 条编译指令全部生成汇编，覆盖 131 个不同的源文件。KV Client 侧 50 条、UCM 侧 58 条和第三方 38 条。KV Client 侧含 `kv_client` 11 条、`kv_transport` 20 条、缓冲区运行时 3 条、两类指标各 1 条、`kv-test` 14 条。项目源文件没有重复编译，zlib 的 15 个源文件分别用于静态和动态目标。五个交付库各有一次链接计划、一次安装计划。 |
| 编译选项 | 在普通用户下用 AArch64 编译器逐项生成汇编。四个 Python 扩展使用镜像默认 Python 路径和 pybind11 生成的可见性参数。AICPU 文件进入源码列表，但其实现受条件编译保护。检查 20 条传输指令只定义 FAKE 提供方。此项不包含最终链接与动态加载。 |
| Python 打包与安装 | Linux x86_64、Python 3.12、setuptools 75.8.2、wheel 0.45.1，执行官方 PEP 517 入口。以已核对的历史 rc10 原生文件模拟 CMake 安装输出，实际运行 Workflow 的重打包和清单校验代码。检查 414 条 RECORD、五库路径、17 个 ELF 字节不变、`auditwheel show`、离线 `pip --target`、主机暂存及安装证据复核。样包只用于接口测试，未上传或执行其中的 ARM64 库。 |
| 看护框架 | Linux 执行 `bash scripts/check-daily-offline.sh --dsh`，441 项 Python 和 17 项 Node 测试通过。DSH CLI 对本地模拟网关完成 TC-02 的 7 次决策与扩展示例的 12 次决策。新增测试见 [Nightly 取包](../tests/test_nightly_wheel.py)、[站点切换](../tests/test_tc02_site.py)和[安装入口](../tests/test_first_install.py)。 |
| 公开下载 | [12 月 22 日第 3 版框架](https://github.com/xiaotangyuan528/inference-regression/tree/6502427a5fb2c31dbc98de7a5e50b7a1ef9a61a1)的 8 份附件均能匿名下载且与发布前的 SHA-256 一致。用回下载的安装器跨北京时间午夜分别查询 20261222 和 20261223。两次查询都发生在首次发布之前，均返回 `NIGHTLY_DOWNLOAD=incomplete` 和退出码 2，无旧包回退。 |

**部署包校验值**

```text
8b231dedfa087019af80e4853f85c220c543f8bc90239986c902a9457b09d1db  install.py
951ffa984617e917e881404a439928f8c8e3709cbf78fa1493f0171ef794b51a  update-tc02.pyz
a31f6729a479c1d6dafc99a69108eac4050f28706febda22f77f3ac93505df21  tc02-a2.tar
```

## ARM64 试包与发布记录

**同一个 GitHub Actions 工作流负责构建和发布。** 旧格式从 Releases 下载一份 UCM＋KV Client Wheel 及 `wheel-result.json`、`SHA256SUMS`。联合格式下载总清单及本站 Wheel。PR 和隔离分支的试包只生成 [Actions 临时产物](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts)，不进入每日取包范围。

| 环节 | 运行证据 | 结论 |
|---|---|---|
| 恢复 Actions | [个人 Fork](https://github.com/xiaotangyuan528/unified-cache-management/actions) | 先停用旧版 `schedule-nightly.yml`、`release-operations.yml` 和 `ucm-pr-cleanup.yml`，恢复后复查三者仍为 `disabled_manually`。 |
| 首次试包 | [51220335341](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51220335341) | 链接独立工具 `kv-test` 时缺 `libascend_hal.so`。编译器告警和未解析的符号见构建日志第 1364 至 1394 行。 |
| 第二次试包 | [51222294453](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51222294453) | 临时跳过工具后能打包，`pip check` 也通过。加载运行库时仍缺同一份驱动库，未放行。 |
| 第三次试包 | [51224346380](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51224346380) · [环境修复](https://github.com/xiaotangyuan528/unified-cache-management/commit/f4e1d4d1ce50fff080387bd80a09f75c0a6cd814) | 恢复默认编译，向构建及验证容器只读挂载真实的 910B ARM64 宿主库。核对 425 个 Wheel 条目、五库链接和加载记录，`kv-test` 和宿主驱动均未入包。 |
| 默认分支 | [试包通过后仅增加一份 Workflow](https://github.com/xiaotangyuan528/unified-cache-management/compare/ac76caa44b63f38a6b37f03c0a276ac2d7119b07...fdf95ff4cfafc01a34bc9fcb92266f3383286c22) | 内容与验证分支一致。开启 `KVCLIENT_NIGHTLY_PUBLISH`，已有发布流程与上游源码不动。 |
| 首次发布 | [51226199367](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51226199367) | 编译、安装及加载通过。上传时请求长度异常，后续修复为显式字节长度并核对上传回执。 |
| A2 公开下载 | [51230180636](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51230180636) · [A2 002](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-nightly/develop-20261223-2) | 发布成功，构建归档和公开附件一致。 |
| A5 独立验包 | [第一次](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51236469363) · [第二次](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51240398462) | 两轮均完成五库加载。实际二进制中 KV Client 与 UCM 使用各自预期的注册接口。 |
| A5 公开下载 | [51242292545](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51242292545) · [A5 001](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-nightly/a5-develop-20261223) | 公开下载、按批次暂存、离线安装文件核对通过。17 个原生库与包内一致。 |

### 与官方 UCM 的关系

官方 [A2 构建](https://github.com/ModelEngine-Group/unified-cache-management/actions/runs/51188347959/job/158107030552) 使用 Ascend manylinux 环境，[运行时验包](https://github.com/ModelEngine-Group/unified-cache-management/actions/runs/51188347959/job/158114152937) 单独在 vLLM-Ascend 镜像中完成。官方 [setup.py](https://github.com/ModelEngine-Group/unified-cache-management/blob/1e3097aa2f336dd981ebce64b999337cc889b1ce/setup.py#L38) 默认关闭 `BUILD_UCM_ASU`。开启后，[根 CMake](https://github.com/ModelEngine-Group/unified-cache-management/blob/1e3097aa2f336dd981ebce64b999337cc889b1ce/CMakeLists.txt#L79-L81) 在同一构建树加入 `kv_semantics`。[子目录](https://github.com/ModelEngine-Group/unified-cache-management/blob/1e3097aa2f336dd981ebce64b999337cc889b1ce/kv_semantics/CMakeLists.txt#L60) 还会编译命令行工具 `kv-test`，它没有 Wheel 安装规则。

TC-02 使用 `vLLM-Ascend → UCMConnector → UcmPipelineStore → ASUStore → KV Client → FAKE`。构建机仅提取并校验 HDK 25.5.1 的 `libascend_hal.so`，不安装系统驱动。实际推理时由 [对应宿主机](../scripts/run-a2-docker-daily.sh) 提供驱动。

**转入正式仓前**　试包 Workflow 的仓库判断和分支试包条件限定在个人 Fork。转入社区前要核对允许发布的仓库、默认分支、试包触发条件及发布变量，并同步调整看护的可信来源。原样提交到其他仓库无法开启对应 Nightly 发布。

## 真实联调还缺哪些证据

- A5 的两组用例已通过[同批试跑](a5-ucm-daily.md#两分钟倒计时双用例同批通过)。正式服务的验收另查[定时现场记录](a5-ucm-daily.md#北京时间调度现场记录)。
- 旧版 A5 [定时补包与去重已实测](a5-ucm-daily.md#2026-年-12-月-26-日自动补包与去重)。新接口仍需在 A2、A5 当日确实缺包时核对派发回执、[定时构建](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)与补包去重、发布后的选包结果，并观察多日运行和异常恢复。
- 出包侧声明 `providers.compiled=["FAKE"]` 与 `providers.validated=[]`。真机结果写入测试报告。真实 ASU 接入另见[同包双后端方案](kvclient-wheel-backends.md)。
