# KV Client Nightly 出包审查与每日看护

**适用范围**　A2、Linux ARM64、CPython 3.12、UCM Connector、KV Client FAKE。每日套件当前只启用 TC-02。出包端产出 Wheel，看护端只读下载、验包并在固定的推理镜像内验证。两边使用独立的仓库、权限和运行编号。

**当前状态**　出包代码位于个人 Fork 的隔离分支，Actions 按现有决定暂停。看护端已经做过接口和离线回归。尚缺真实 ARM64 出包、匿名下载以及 A2 运行的同一轮证据。历史 A5 的 rc13、rc16 的历史构建和本次离线样包分别记录，不能替代本轮证据。

## 最短操作路径

从[看护框架下载页](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261222.3)取得 [install.py](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261222.3/install.py) 并核对该文件的 SHA-256。部署包随附框架和工具，业务 Wheel 在运行时从[出包仓](https://github.com/xiaotangyuan528/unified-cache-management/releases)获取。

### 先验证取包

```bash
python3 install.py --verify-nightly
```

需要 Git、Python 3.9 以上和可信 HTTPS。可以在完整的框架检出目录运行，也可以直接运行下载页提供的独立安装器。后者先核对所绑定的部署包，再从包内检出固定提交。无需 root、Docker、模型或 NPU。通过时输出 `NIGHTLY_DOWNLOAD=verified`，表示已核对实际下载的 Wheel 及发布来源。没有当日包或校验失败时返回 2。需要企业证书时为验包和安装命令添加 `--ca-bundle /path/to/company-ca.pem`。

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

先按[更新已有站点](tc02-download.md#更新已有站点)核对支持的升级基线。旧版用本次 `update-tc02.pyz` 只更新代码，不附加固定版本或启动参数。新版直接执行下面的命令。

```bash
cd /opt/inference-regression
bash deploy/daily/tc02.sh settings --nightly --notify off
python3 daily.py check && python3 daily.py run
```

切换会移除旧候选锁、备用下载源及证书例外，关闭自动补构建和 RC 发布。继续使用原镜像、模型和代理。原定时器维持原状。启用前用 `systemctl cat kvclient-daily.timer` 核对触发时间。若仍为 01:00，可用 `systemctl edit kvclient-daily.timer` 添加如下覆盖项，再核对生效时间和任务窗口。

```ini
[Timer]
OnCalendar=
OnCalendar=*-*-* 03:00:00 Asia/Shanghai
```

已启用的定时器需要在调整后重新加载并重启定时器才能采用新时间。仅在确认启用后使用 `systemctl enable --now kvclient-daily.timer`。切回按上游提交选候选包用 `bash deploy/daily/tc02.sh settings --follow-latest`。A5 保留[原有固定版本入口](tc02-download.md)，当前 Nightly 对 A5 拒绝选包。

## 出包逻辑核对表

基于 [官方 1e3097a](https://github.com/ModelEngine-Group/unified-cache-management/tree/1e3097aa2f336dd981ebce64b999337cc889b1ce) 和 [出包 Workflow 9b191bc5](https://github.com/xiaotangyuan528/unified-cache-management/blob/9b191bc58ee82d46c4866fe854189abb37169551/.github/workflows/kvclient-wheel.yml) 复核。[完整差异](https://github.com/xiaotangyuan528/unified-cache-management/compare/1e3097aa2f336dd981ebce64b999337cc889b1ce...9b191bc58ee82d46c4866fe854189abb37169551)仅新增一个 Workflow。

| 检查位置 | 本次核对结论 |
|---|---|
| 官方入口 | 官方 PR 由 `pull-request.yml` 到 `_native-wheel-gate.yml`，评论构建走 `ucm-build-bot.yml`。定时由 `schedule-nightly.yml` 分发给 `release-nightly.yml`，与 `release-tag.yml` 共用 `release-ucm.yml`。这些原生 Wheel 路径汇入 `_build-wheel.yml`。Toolkit、镜像、Chart、清理与 PyPI 逻辑保持原样。 |
| 独立入口和隔离 | 独立 Workflow 复用源码自带的 PEP 517 和 CMake。UCM 的 `setup.py`、CMake、Dockerfile、`version.ini` 和原有发布文件无改动。仓库旧版 RC 工作流不参与 Nightly。 |
| 自动 PR | 面向 `develop`，处理新建、更新、重开和转为可评审。跳过草稿，核对变更文件及重命名前路径，文件列表不完整时保守构建。固定 PR 合并提交，仅交付 Actions Artifact。 |
| 指定 PR 和预览 | 有权人员通过 `/kvclient-build wheel profile=ascend-arm64-cp312` 或手动 `pr-head` 测试 PR 头提交。独立分支受限 push 试包校验差异，仅使用审核基线。手动 `preview` 解析官方分支。以上均不能发布。 |
| Nightly | 北京时间 02:00 或受控手动触发。必须由指定 Fork 默认分支执行。固定本轮解析到的官方 `develop` 源码 SHA，另记 Workflow SHA。任务创建时间换算为北京时间业务日。只有发布开关 `KVCLIENT_NIGHTLY_PUBLISH=true` 且构建通过后才允许发布。 |
| 版本和重跑 | PR 版本包含 PR 编号、merge 或 head 以及提交前缀。Nightly 用 `0.1.0.devYYYYMMDDNNN+develop`，NNN 为 001 至 999。首个标签为 `kvclient-nightly/develop-YYYYMMDD`，第二个起带整数后缀。按现有预发布、草稿、标签和预留序号分配，构建重试占新号，发布重试只补原构建。冲突或耗尽时停止。 |
| 构建环境 | ARM64 runner，固定 CANN 9.1.0 镜像摘要，CPython 3.12，系统 GCC/G++ 11.5.0，保留上游 Release 优化和告警。GCC 14 在官方 `router.cc` 上的报错已独立复现。没有为绕过告警修改业务源码。 |
| 联合编译 | `PLATFORM=ascend`、`UCM_BUILD_CPU_ARCH=arm64`、`UCM_MAJOR_VERSION=1`、`BUILD_UCM_ASU=1`，仅调用一次 `python3.12 -m build --no-isolation --wheel`。根 CMake 以 `add_subdirectory(kv_semantics)` 纳入 KV Client。官方 `setup.py` 默认关闭该适配。只构建 v1，核对生成的 v1 目录与缓存值。 |
| 后端和编译次数 | FAKE 开、AICPU/AIV 关、单测开关关。上游还单独构建 `kv-test` 工具。检查编译清单中 KV Client 源文件唯一、`router.cc` 仅一次、FAKE 编译定义生效。UCM 与 KV Client 两侧的 `ASCEND_SUPPORTS_REGISTER_PIN` 均开。当前产物仅验证 FAKE，真实盘框算子和内网库不得入包。 |
| 五个产物 | `libkv_client.so`、`libkv_transport.so`、`libkv_metrics.so`、`libasustore.so`、`libkv_metrics_ucm_adapter.so`。各目标应仅链接一次、仅安装一次，在 Wheel 的 `ucm/store/asu/` 下各出现一份。构建日志、CMakeCache、编译命令与安装清单互相核对。 |
| Wheel 组装 | 从唯一原始 Wheel 生成独立发行名 `uc-manager-kvclient-fake`。修改发行元数据及对应路径，重建 RECORD。校验名称、版本、ABI、平台、成员摘要、ELF 架构、依赖和路径。原生载荷逐字节保留。执行 `auditwheel show` 检查依赖。 |
| 安装和加载门禁 | 第二个干净 ARM64 容器安装最终 Wheel，运行 `pip check`，核对实际导入位置、已安装 ELF 与原包一致，检查依赖并用 `RTLD_NOW` 加载五库，核对进程中加载的路径。这里列出的是必须执行的检查，尚待真实运行日志证明。 |
| 发布权限 | 受信任务单独盘点草稿并发布，具有写权限的任务不执行 PR 代码。构建任务只读。草稿禁止覆盖已有附件，完整校验后设为预发布且不抢占 Latest。匿名下载三份附件复核。PR 产物、正式版和历史 RC 不在每日选包范围。 |

## 看护端如何验收

1. [取包器](../scripts/daily/nightly_wheel.py)按[来源配置](../config/sources.json)和[目标配置](../config/nightly-wheel.json)分页查找当日公开的最大整数序号。核对预发布标志、标签所指提交、出包仓、Workflow 文件、默认分支、事件、构建轮次和最终成功状态。最高编号异常时停止。构建期间上游又有提交，不改变本批已选源码。
2. 只接受同一个 Release 的 Wheel、`wheel-result.json` 和 `SHA256SUMS`。将 Release 和附件 ID、下载链接、业务日期、构建与发布轮次、源码与 Workflow SHA、文件长度和摘要写入 `batch.*/summary.json`。主机一次暂存，按只读目录挂载到容器。清单与校验文件在选包和下载阶段都要一致。
3. [容器下载任务](../tasks/daily/download.py)复查已锁定的暂存内容。[安装任务](../tasks/daily/install.sh)核对实际导入的 UCM、版本和原生库，在 `output/runtime/nightly-install.json` 留证。归档复验重新从 Wheel 提取预期摘要逐项核对。缺证据时不能通过。
4. TC-02 写入检查包含回答正确、无相关错误、KV Client 写入、逐层写入。回读检查包含回答正确、无相关错误、外部命中、KV Client 加载、逐层等待完成、读到本轮写入对象。两轮检查和实际运行记录必须属于同一批次。单有 HTTP 200 或命中率不能证明通过。
5. 用 `python3 /opt/inference-regression/daily.py report --verify` 复核归档。定时验收另查定时器、服务日志、资源释放、故障后恢复和通知回执。手动触发不证明定时执行。共享卡、关闭通知的功能回归与正式验收分开记录。Nightly 渠道没有 RC 写权限。

## 真实联调还缺哪些证据

- 出包侧先在获准的隔离环境跑 ARM64 试包，保存目标提交、Actions run、编译与安装日志。确认单次构建、五库加载、清洁安装通过后，再由仓库维护者决定默认分支和 Nightly 发布。当前不会自动修改 Fork 设置。[GitHub 定时任务按默认分支运行](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)。
- 出包仓生成真实预发布后，使用本页验包命令记录标签、Wheel SHA-256 和 Workflow run ID。用同一版本运行 A2 的 TC-02，保留批次、用例 run ID、安装证据、写入 4 项、回读 6 项和清理结果。核对这两次操作选择的标签和摘要，跨批次遇到更新时以实际归档为准。
- 出包侧声明 `providers.compiled=["FAKE"]` 与 `providers.validated=[]`。真机结果写入测试报告。真实 ASU 接入另见[同包双后端方案](kvclient-wheel-backends.md)。
