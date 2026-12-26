# A5 每日看护

## 正式四用例站点

本版 A5 使用[正式清单](../config/sites/a5-daily.json)。共享八卡按以下顺序串行使用，每组独立创建容器，只读挂载模型，分别保存 FAKE 文件、日志与断言。通用套件和原双用例配置保持兼容。

| 顺序 | 模型 | 依赖 | 缓存方式 |
|---|---|---|---|
| TC-01 | DeepSeek-V4.1-Flash | 当日 A5 Nightly Wheel | 整 Block |
| TC-02 | MiniMax-M2.7 W8A8 | 同批同摘要的 Wheel | 逐层 |
| TC-03 | GLM-5.3-Flash W8A8_MXFP8 | Mooncake 插件 0.1.0rc4 和受管 Master | 逐层 |
| TC-04 | DeepSeek-V4.1-Flash FP8 | 同批同摘要的 Mooncake 插件和独立 Master | SGLang 整 Block 写入与重启预取 |

TC-04 使用独立验证通过的成品镜像 `540e82f841f3`。模型目录与 TC-01 共用，只读挂载。每个用例独立安装并记录结果。四组的容器时限加等包窗口共 56,400 秒，低于现有 72,000 秒服务上限。

在现有补偿调度已启用、看护和联调空闲的 A5 上，用 root 下载并核对[当前升级包](tc02-download.md#更新已有站点)。在其下载目录内执行以下命令。只升级双用例站点时沿用下节步骤。

```bash
/usr/bin/python3 -I -B update-tc02.pyz --site-plan a5-daily &&
/usr/bin/python3 -I -B -u /opt/inference-regression/deploy/daily/beijing_schedule.py apply-a5
```

[13:00 正式批次](daily-harness-design.md#四用例正式定时结果)已通过。由验证时段切回每天北京时间 03:00 时，两行都要执行。若补偿服务已按 03:00 等待，只执行第一行（去掉末尾 `&&`），再用 `python3 /opt/inference-regression/deploy/daily/beijing_schedule.py status` 核对时间。

第一步核对原绑定、模型和镜像，按清单补齐缺少的用例并设置顺序。已有用例不会被静默移除，站点凭据、代理、证书和资源设置保留。第二步切换[已安装的补偿调度](beijing-schedule.md)，核对 `BEIJING_TIMER=waiting Beijing 03:00` 和下次目标日期。两步分别输出 `UPGRADE_BACKUP` 与 `CLOCK_BACKUP`，请留在本机。调度应用失败时检查原服务和目标时间，代码及站点升级与调度切换是两次独立操作。需要整体退回时，在服务空闲时按配套备份恢复原提交、`nightly.json`、`daily.env` 和调度器及单元文件，再重载并核对原排期。

正式服务用 Script，不访问 DSH 模型网关。只在明确启用补包时，正式定时批次可以为缺失的当日 Wheel 补触发一次。等待期间按清单顺序执行，超时后继续独立的 Mooncake 组。对显存回收有延迟的共享卡，在交接时按需等待并重新预检。任一组失败均保留该组证据。详见[组装和隔离规则](daily-assembly-review.md)。

```bash
python3 /opt/inference-regression/daily.py status
journalctl -u kvclient-beijing-clock.service -u kvclient-daily.service --no-pager -o cat | grep -E '^(DISPATCHED=|BATCH_REPORT=|NIGHTLY_API=|NIGHTLY_DISPATCH=|Running TC-|HBM_HANDOFF=|DAILY_STATUS=)' | tail -24
python3 /opt/inference-regression/daily.py report --verify --service
```

按 `BATCH_REPORT` 核对本次业务日期及批次。默认目录为 `/home/kvclient-daily/YYYY-MM-DD/daily-HHMMSS-随机串/`，历史平铺报告仍可查询。需要指定已有批次时加 `--batch batch.批次后缀`。核对 `trial=false`、实际顺序、四组功能证据与资源释放、`caseStatus=passed` 和 `serviceExitCode=0`。仅看到 `verified` 不能判定业务通过。

## 双用例兼容配置

每批选择并校验一份当日 A5 Nightly Wheel，在同一台 950PR 上串行运行两组。每组新建容器，八张卡先供 MiniMax 使用，清理完成再供 DeepSeek 使用。各自安装同一份 Wheel，分别保留引擎日志、FAKE 目录与两份业务报告。

| 顺序 | 用例 | 模型与并行配置 | 缓存方式 | 已核对的独立运行 |
|---|---|---|---|---|
| 1 | [TC-02](tc02-a5-nightly.md#现场验证记录) | MiniMax-M2.7 W8A8，TP8 | 逐层 | Nightly 服务通过 |
| 2 | [TC-01](tc01-a5-trial.md) | DeepSeek-V4.1-Flash，TP1、DP8 | 整 Block | 两轮写入 5/5、回读 6/6 |

两组均使用 vLLM-Ascend、UCM Connector、KV Client 和 FAKE。两份成品镜像、模型目录与顺序见 [A5 站点示例](../config/a5-ucm-site.json)。示例使用 Script 和共享八卡。通用套件仍默认只选 TC-02，其他机器不受影响。

## 已有 A5 站点

适用于已经在本机验证过两组的 v2 Nightly 站点。先核对当前任务和定时器均空闲，并从[同一版部署包](tc02-download.md)下载和校验 `update-tc02.pyz`。使用 root 在宿主机执行以下命令。成品镜像须已存在于本机，模型目录须直接包含配置、分词器和权重分片。

```bash
/usr/bin/python3 -I -B update-tc02.pyz --add-case TC-01 sha256:c1fde765b9d7a9e8fd80caa0e3e48cb2344edd8120e14d233f85224e3158133e /home/models/DeepSeek-V4.1-Flash/deepseek-ai/DeepSeek-V4___1-Flash
```

已有完整安装包时，也可以给同版本的 `python3 install.py --upgrade` 传入相同的 `--add-case` 参数。两种方式任选其一。只运行普通升级会保留原有清单。站点使用 `assignments` 或 `assignments_file` 时，在原指派表中维护执行顺序和对应模型、镜像映射。

升级会输出 `UPGRADE_BACKUP`，目录内有升级前的提交号和两份站点配置。请仅在本机保管。镜像检查使用无网络、无设备的短时容器。两组输入均通过后才更新框架和 `nightly.json`。重复添加同一组不会改变顺序。保留原模型、通知、代理、证书与定时器，命令本身不启动推理。

## 首次部署

下载同一版本的 [install.py 和归档](tc02-download.md)，将[示例配置](../config/a5-ucm-site.json)保存为 `a5-ucm-site.json`。按实际机器核对本地镜像完整 ID 和宿主机模型路径。成品镜像 ID 不能用作远程拉取地址。

```bash
python3 install.py --nightly --site "$PWD/a5-ucm-site.json" --notify off --import-https-proxy-if-set
```

使用企业证书时，按[部署说明](tc02-a5-nightly.md)配置可信 CA。首次部署包括预检，不自动打开定时器。

## 核对计划和同批结果

在默认安装目录运行以下预览。它读取服务配置，不下载 Wheel、不占卡。

```bash
systemd-run --wait --pipe --quiet -p EnvironmentFile=/etc/ucm-daily/daily.env -p WorkingDirectory=/opt/inference-regression /usr/bin/python3 -B scripts/daily/nightly.py /etc/ucm-daily/nightly.json --plan
```

检查 `scheduledCases` 与 `enabledCases` 均为 `["TC-02", "TC-01"]`，`mode` 为 `script`，`selection.source` 为 `nightly`，`errors` 为空。核对 `selection.businessDate` 与实际北京时间日期一致。主机时钟偏快可能提前跨日。时钟偏差较大时，先用[独立脚本](beijing-schedule.md)核对目标时刻的取包日，避免直接按主机时钟启用原日历。

八卡资源可用且当日已出包时，手动触发原服务。

```bash
bash /opt/inference-regression/deploy/daily/tc02.sh manual
```

手动入口与定时器均调用 `kvclient-daily.service`，经 `nightly.py`、`scripts/run-a2-docker-daily.sh` 进入容器的 `scripts/run-daily.sh`。Script 按 Workflow 顺序执行，无需模型网关。摘要应有两个运行 ID、同一 Wheel 摘要和不同镜像 ID。每组分别核对首次回答、缓存写入、重启后的外部命中、加载完成、原对象读取及回读答案。任一组未完成或失败均不能报整批通过。

只有同一份 `BATCH_REPORT` 中两组都通过，并且服务输出 `DAILY_STATUS=passed` 及 `SERVICE_EXIT=0`，才能记录为双用例同批功能通过。共享、通知关闭、手动触发的结果不证明 RC 放行、消息送达、DSH 编排或长期定时。TC-05 仍在 UCM 正式放行范围内。

如需临时恢复单组，确认服务和定时器空闲后，将本机 `nightly.json` 的 `enabled_cases` 设为 `["TC-02"]` 并重新预览。保留双用例镜像及模型路径即可。

### 查看当前进度

在宿主机运行第一行查看最近一批的当前阶段，第二行持续跟踪服务输出。按 Ctrl+C 只退出查看。第三行在结束后核对业务断言、资源释放、服务日志和定时来源。

```bash
python3 /opt/inference-regression/daily.py status
journalctl -fu kvclient-daily.service -o cat
python3 /opt/inference-regression/daily.py report --verify --service
```

`status` 和 `report` 都可以加 `--batch batch._5tpbdfr` 精确选择一个批次。默认跳过预检，选择最近一次实际运行。服务类型为 `oneshot`，执行期间通常为 `activating`，成功结束后可能为 `inactive`。

执行完成后核对 `status=verified`、`caseStatus=passed`、`serviceExitCode=0`。两组用例均应出现在 `functionalEvidence` 与 `resourcesReleased` 中。确认定时执行还需 `service.serviceJournal`、`service.timerJournal` 均为 `true`。账号核验见[最近一批是否用了站点令牌](nightly-wheel.md#验证最近一批是否用了站点令牌)。

## 验证记录

### A5 站点升级与执行计划

2026 年 12 月 24 日，现场用[小升级包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261224.2)从 `1732041` 升至 [ce18f9a](https://github.com/xiaotangyuan528/inference-regression/commit/ce18f9aeff115377ee03625b87caf419eb750156)。升级包 SHA-256 核对通过，原配置已在本机备份。返回 `CASE_ENABLED=TC-01`。服务和定时器保持原状。

| 现场核对项 | 结果 |
|---|---|
| 模型与镜像 | MiniMax 214.92 GiB、DeepSeek 475.25 GiB。两个成品镜像完整 ID 均与站点示例一致 |
| 指派和选包 | `source=site`、`strategy=script`、`trial=false`。按 Nightly 选包，预览业务日为 `20261224` |
| 范围与顺序 | `scheduledCases` 与 `enabledCases` 均为 TC-02 → TC-01。TC-03、TC-04 和 TC-05 均未启用。两类配置错误均为空 |
| 计划一致性 | 用站点示例重新生成计划，5 个用例的计划摘要及用例定义、部署、配置、放行策略 4 个摘要全部匹配。配置摘要为 `d5a53d1c2fd354a620d9f42d8bb594221e17d1c5ad8a4271f3977d09d42afc02` |
| 时间预算 | 每组容器上限 9600 秒，等包上限 3000 秒，合计 22200 秒，低于服务模板上限 72000 秒 |

升级时只核对站点配置和执行计划，未取新包或执行推理。`scheduledCases` 表示服务启动时执行的清单。下一次触发时间按下方调度模式查询。

### 两分钟倒计时双用例同批通过

2026 年 12 月 24 日，A5 临时入口 `kvclient-2min-test.service` 触发 Script 批次 `batch.72t6pcwg/summary.json`。现场摘要为 `source=nightly`、`businessDate=20261224`、`status=passed`。服务返回 `DAILY_STATUS=passed NOTIFICATION=disabled SERVICE_EXIT=0`，两组各返回 0。

| 顺序 | 用例 | 运行 ID | 写入 | 重启回读 |
| --- | --- | --- | --- | --- |
| 1 | TC-02 · MiniMax-M2.7 逐层 | `9cc9e2af-6e75-4d46-832f-8f4c06c35142` | 4/4 | 6/6 |
| 2 | TC-01 · DeepSeek-V4.1-Flash 整 Block | `c4eca248-438d-43d3-85c5-2acbba62669c` | 5/5 | 6/6 |

两个运行目录的 `output/wheel-result.json` 都指向 [A5 Nightly 第 2 版](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-nightly%2Fa5-develop-20261224-2) `0.1.0.dev20261224002+develop.a5`。两份清单和已下载 Wheel 的 SHA-256 一致，均为 `5296e44e748ec782b1bbdfb19959bbaa9d2d5e08760bed69c7235c4d95923c66`。[构建记录 51493390931](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51493390931) 对应源码 `ca0eb894b6d6f44443b7661b1f44bb6b3901465a`。

两组 `output/write/test-report.json` 与 `output/readback/test-report.json` 合计 21/21 项通过。镜像绑定见 [A5 站点配置](../config/a5-ucm-site.json)。本批证明两组可用同一个 Nightly 包顺序执行。[正式定时任务](#北京时间调度现场记录)单独记录。

### 北京时间调度现场记录

2026 年 12 月 24 日，北京时间 17:41，A5 已安装[北京时间调度脚本](https://github.com/xiaotangyuan528/inference-regression/blob/976ad8e75b56de6080bdc7cb7b7d38e68c6ffa7e/deploy/daily/beijing_schedule.py)。现场核对 SHA-256 后先预览再启用，返回 `PLAN=compensated`、`BUSINESS_DATE=20261225`、`BEIJING_TIMER=waiting`。主机快约 28,796 秒，系统时间保持原状。

| 现场证据 | 含义 |
| --- | --- |
| `kvclient-beijing-clock.service active enabled` | 每天计算北京时间 03:00，已设置开机恢复 |
| `Beijing 03:00 target 2026-12-25T03:00:00+08:00` | 若偏差不变，首次触发时主机约显示 10:59:56 |
| `kvclient-daily.timer inactive disabled`，`OnActiveUSec=2min`，`next_elapse=0` | 上次倒计时未排期，补偿服务到点再启动原定时器 |
| `kvclient-daily.service inactive static` | 原服务等待触发。站点沿用 Script、TC-02 → TC-01，通知关闭 |

查看排期用 `systemctl status kvclient-beijing-clock.service --no-pager`。查看取包和执行结果用 `journalctl -u kvclient-daily.service -n 150 --no-pager -o cat`。核对同一批次的 `NIGHTLY=`、两个运行 ID、四份测试报告和最终状态。详情见[调度操作说明](beijing-schedule.md)。

#### 2026 年 12 月 25 日首次正式调度

12 月 24 日，[第 1 次构建](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51453079781)失败且发布步骤跳过。[第 2 次构建](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51493390931)由蓝区脚本单次触发并发布。同日 A5 只有一份公开包。12 月 25 日上午复核时，只有 GitHub 定时运行记录，蓝区每日 02:00 仍缺少长期运行回执。

- 服务日志显示 `DISPATCHED=20261225`。A5 的 `ce18f9a` 版本启动 Script 批次 `batch.94c6sa33`。日志摘录没有时间戳，无法据此核定触发秒数。
- 在 `release-selection` 阶段匿名 GitHub API 额度耗尽。结果为 `incomplete`，退出码 2，通知关闭。没有选定 Wheel，TC-02、TC-01 均未启动。现场证据为 `/home/kvclient-daily/reports/ucm-daily/batch.94c6sa33/summary.json` 对应的服务日志。
- [构建 51677655695](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51677655695)于北京时间 06:22:45 创建并开始，[A5 第 1 版](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-nightly/a5-develop-20261225)于 06:31:54 发布。即使额度充足，按 03:00 开始和默认 50 分钟等待，也会先超时。
- 工作站通过现有账号独立核验了 `0.1.0.dev20261225001+develop.a5`。源码 `d161600131afa84133c91e09e11655289198209a`，Wheel SHA-256 为 `f00b433135e698da00291824a240f5b1baee3540ef07602d1480a74245289b47`。此项独立核验只证明工作站能取到制品。

#### 2026 年 12 月 25 日持续看护的账号取包验证

A5 使用[正式调度脚本 9f20b42](https://github.com/xiaotangyuan528/inference-regression/blob/9f20b42278ad8c695b67533f22d0f517e365706e/deploy/daily/beijing_schedule.py)将当日第二次目标设在北京时间 11:10。站点快约 28,796 秒，预计主机显示 19:09:56。保留 03:00 的调度记录，不调整整机时间。

- 正式服务批次 `batch._5tpbdfr` 的日志先显示 `NIGHTLY_QUERY=20261225 TARGET=a5 AUTH=configured WAIT_SECONDS=18000 POLL_SECONDS=600`，随后显示 `NIGHTLY_API=authenticated LIMIT=5000 REMAINING=4954`。GitHub 已确认站点账号。可用[本批身份检查](nightly-wheel.md#验证最近一批是否用了站点令牌)复核。
- 选中 `kvclient-nightly/a5-develop-20261225`，Release ID `496675733`，构建 `51677655695`。版本、源码和 Wheel 摘要均与上述独立核验一致。当日已有包，本批未实际发送构建请求，无法据此验证 Actions 写权限或缺包等待时长。
- 现场执行 `python3 /opt/inference-regression/daily.py report --batch batch._5tpbdfr --verify --service`，返回 `status=verified`、`caseStatus=passed`、`serviceExitCode=0`。两组用例均出现在 `functionalEvidence` 和 `resourcesReleased`。归档位于 `/home/kvclient-daily/reports/ucm-daily/batch._5tpbdfr/summary.json`。

| 顺序 | 用例 | 运行 ID | 业务核验 | 资源释放 |
| --- | --- | --- | --- | --- |
| 1 | TC-02 | `d5f86068-7457-4fe6-a04b-db4f2687136b` | 通过 | 已确认 |
| 2 | TC-01 | `174513cf-60e5-447d-9bbf-b5bc382cec5e` | 通过 | 已确认 |

两组报告的版本都是 `0.1.0.dev20261225001+develop.a5`，源码提交均为 `d161600131afa84133c91e09e11655289198209a`。本批为 Script，`trial=false`，`service.result=passed`，`serviceJournal=true`，`timerJournal=true`。这些记录共同确认本批由正式定时器触发。站点启用 `UCM_DAILY_NIGHTLY_DISPATCH=1`。首次查询已有当日包，未触发第二次构建。

本次使用共享卡，通知关闭，未执行 RC 放行。`localRecovery=unconfirmed` 表示缺少可配对的本地故障恢复演练。

#### 2026 年 12 月 25 日恢复凌晨排期

北京时间 12:31，A5 校验并应用[升级包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261225.4)，框架提交为 `88d2193971e3b0b5eab8e31ee51d9c3cb6a827b4`。现场确认沿用固定镜像和服务单元，站点继续按 Script 串行运行 TC-02 → TC-01，通知关闭。

| 现场回执 | 含义 |
| --- | --- |
| `Beijing 11:10 target 2026-12-26T11:10:00+08:00` | 切换前读到的旧目标 |
| `CLOCK_BACKUP=/var/lib/kvclient-beijing-clock/before-slot-qrhs7eal` | 切换前的调度脚本和服务单元备份 |
| `BEIJING_TIMER=waiting Beijing 03:00 target 2026-12-26T03:00:00+08:00` | 已核对调度服务正在运行、已启用开机启动，且新目标为次日北京时间 03:00 |

本次按[北京时间补偿方案](beijing-schedule.md)设置排期，未调整主机时钟。主机快 28,796 秒，偏差不变时预计显示 12 月 26 日 10:59:56。原定时器处于 `inactive disabled`，残留的两分钟设置未在倒计时。到点后由补偿服务启动原定时器，无需手动启用第二次。

#### 2026 年 12 月 26 日自动补包与去重

北京时间 03:00 档的正式批次 `batch.cz2vrkrz` 通过。A5 在当天缺包时发起构建，两个用例都使用该次构建发布的 Wheel。晚到的 GitHub 定时任务跳过了构建和发布。

| 北京时间 | 可核对的证据 |
| --- | --- |
| 03:00 档 | `DISPATCHED=20261226 TIMER=kvclient-daily.timer`。服务查询当天 A5 包，`NIGHTLY_API=authenticated LIMIT=5000 REMAINING=4999` 确认账号认证成功。 |
| 03:00:26 | [站点补触发的工作流](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51833112704)启动。站点补包回执中的 `RUN=51833112704` 与后续选包记录中的 `BUILD_RUN=51833112704` 一致。 |
| 03:06:14 | [A5 Nightly 发布](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-nightly/a5-develop-20261226)，Release ID 为 `497634618`。从补触发到发布用时 5 分 48 秒。 |
| 06:20:38 | [原定 02:00 的工作流](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51856634168)启动。[计划检查](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51856634168/job/160321752969)发现同日同芯片的标签已发布，`build` 和 `publish` 均为 `skipped`。 |

两组使用 `0.1.0.dev20261226001+develop.a5`，源码提交为 `c9875b04e8d1577b44735e5eeb0f39d7b0b76a0b`。站点记录的 Wheel SHA-256 与 GitHub 发布附件一致，为 `753c8b855c0b3913a414a1be8deb82e470b8c404b3f512bc58908df6a4210764`。

| 顺序 | 用例 | 运行 ID | 六步耗时合计 | 业务核验 | 资源释放 |
| --- | --- | --- | --- | --- | --- |
| 1 | TC-02 | `fdf078f3-4983-4fac-b6f1-c845206bc3a8` | 566.287 秒 | 通过 | 已确认 |
| 2 | TC-01 | `c2755ff6-6ce8-4bda-9013-15e067f57d2d` | 1068.281 秒 | 通过 | 已确认 |

现场报告和派发回执保存在 `/home/kvclient-daily/reports/ucm-daily/batch.cz2vrkrz/` 下的 `summary.json` 与 `nightly-dispatch.json`。按批次运行 `python3 /opt/inference-regression/daily.py report --batch batch.cz2vrkrz --verify --service` 可复核。现场核验得到 `status=verified`、`service.result=passed`、`serviceExitCode=0`，定时器与服务日志匹配，归档已写入。六步耗时不含等包、编排和清理。

本批按 Script 串行执行，`trial=false`，共享八卡，通知关闭，不参与 RC 放行。前一批 `batch._5tpbdfr` 也已通过，缺少配对的本地故障注入演练，故 `localRecovery=unconfirmed`。本次验证覆盖缺包后补触发和发布后去重，未覆盖两个构建同时抢占的情况。含 TC-03 的[混合制品验收](a5-assembly-trial.md)单独进行。

### 隔离环境回归

2026 年 12 月 25 日，[03:00 版看护部署包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261225.4)对应提交 `88d2193`。已通过公开链接重新下载 8 个附件，逐一核对长度和 SHA-256。另行校验了该提交的调度脚本。

在隔离 Linux 环境分别用 `update-tc02.pyz` 和 `install.py --upgrade` 升级模拟站点。两次都从 `c647f90` 和 11:10 调度器开始，保留站点配置和测试凭据，目标均切换至次日北京时间 03:00。回放使用 12 月 25 日真实 A5 Wheel，时钟、GitHub 接口、systemd、Docker 和推理使用模拟实现。离线回归通过 520 项 Python 测试、17 项 Node 测试及两组 DSH 回环。

#### 12 月 24 日双用例部署演练

2026 年 12 月 24 日，使用两组 A5 **独立实机结果**核对镜像、Nightly 版本与摘要。以下为隔离 Linux 环境的**同批模拟结果**。使用实际部署包和已校验的 `0.1.0.dev20261224002+develop.a5` Wheel，以本地文件重放下载，模拟 systemd、Docker、设备、安装与推理服务。

| 检查 | 结果 |
|---|---|
| 从 `1732041` 升级 | 小升级包和完整安装器均保留原服务、定时器、网络设置及 MiniMax 绑定。备份可核对原提交与两个站点文件。重复追加不改变清单 |
| 输入不完整 | 错误镜像 ID、权重缺失均在切换前停止，原版本与配置保持不变 |
| 首装和两组同批执行 | `--site` 预检通过。先 TC-02 后 TC-01，只下载一次 Wheel。两组各有一个运行 ID，写入与回读检查分别为 4/4、6/6 和 5/5、6/6 |
| 失败隔离 | 模拟 TC-02 容器启动失败，TC-01 完整执行，批次返回 `incomplete` |

实机结果分别见[倒计时试跑](#两分钟倒计时双用例同批通过)和[正式定时验证](#北京时间调度现场记录)。
