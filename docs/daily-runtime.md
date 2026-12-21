# 每日构建运行接口

每日看护由 A2 宿主机运行 Docker。默认通过模型网关启动 DSH headless，脚本模式用于独立排障。

正式每日看护使用[同一套部署和定时入口](nightly.md)。主机按已启用组锁定源码并下载、校验候选。`nightly.py` 经 `matrix.py` 调用 `scripts/run-a2-docker-daily.sh dsh`，每组使用固定成品镜像 ID，模型和候选目录只读挂载。DSH 在容器中复核包并驱动安装、推理、写入、重启和回读。主机保存报告并汇总通知。`script` 仅用于明确指定的排障或对照。

| 调整内容 | 修改位置 |
|---|---|
| 任务顺序、依赖、报告路径 | 候选包从只读用例计划生成 workflow.json，未指定用例时沿用 workflows/daily-wheel.json。源码构建使用 workflows/daily.json |
| 双仓出包、选包 | scripts/daily/delivery.py、candidates.py、releases.py |
| 镜像准备、设备与模型预检 | scripts/daily/images.py、preflight.py |
| 批次执行、结果校验与周级 RC | scripts/daily/nightly.py、evidence.py、promotion.py |
| 编排策略 | lib/controller.mjs；模型协议在 lib/dsh.mjs |
| 构建与安装 | tasks/daily/source.sh、build.sh、install.sh |
| 引擎与用例 | tasks/daily/engine.sh、examples/existing-vllm/managed-task.sh 和 probe.mjs |
| 宿主机设备、镜像、挂载 | scripts/run-a2-docker-daily.sh |
| 归档、失败通知与发送渠道 | scripts/daily/finalize.py、notify.py、xiaoluban.py |

每次启动预分配运行 ID。任务在该运行的 output 目录交接源码 SHA、Wheel 和校验文件、安装环境和引擎记录。写入和回读使用同一运行 ID。引擎跨步骤存活，清理前检查进程组的运行归属。各步记录、决策及 result.json 位于会话目录的运行 ID 子目录。daily-result.json 提供模式、异常阶段、退出码、清理结果和产物索引。脚本模式旧的两个子运行合并为一个；test-run-ids.txt 对应这一条真实运行。

配置 UCM_XIAOLUBAN_TOKEN 和 UCM_XIAOLUBAN_RECEIVER 后，按批次策略通知。Docker 模式由宿主机发送。notification.json 记录发送状态；业务退出码独立保留。补发命令为 `python3 scripts/daily/notify.py "$session"`。对 sending 或 unknown，先核对实际送达，再按需添加 --retry-unknown。

资源冲突由共享目录中的锁拒绝。若控制进程被强杀，保留原记录，在原 PID 命名空间核对残留资源，使用已有 cli.mjs cleanup 接口并检查 recovery.json。宿主机失电后的外部定时巡检需由部署平台接入。

目标 A2 上应分别复核运行、清理及 WeLink 送达。

### 任务交接与收尾

`tasks/daily/profile.json` 将步骤映射到执行程序，声明输入、输出和相对路径。只有任务成功且输出存在时才记录交接；下游执行前检查运行 ID、路径及文件是否存在。Wheel 内容仍由 SHA256 校验，业务通过标准仍由断言决定。每轮交接记录位于 output/handoffs。

Docker 宿主机拥有最终归档和通知；容器只回传退出码、工作阶段及核心结果。DSH 每次决策得到可运行步骤、可读日志和剩余决策数。

通知策略由 UCM_NOTIFY_WHEN 控制。failure 仅通知异常（未指定策略时的默认值），always 同时通知成功（新部署模板），off 关闭自动发送。显式补发仍按会话检查送达记录。

调度侧可用 `python3 scripts/daily/audit.py "$UCM_DAILY_ARCHIVE"` 列出未收尾的运行，其中也可能有正在执行的任务。该命令只读；释放设备前需核实原控制器及容器状态。

## TC-02 单机 A2 逐层用例

首次部署由[套件清单](../testcases/kvclient/suite.yaml)仅启用 TC-02。[站点配置](../examples/nightly.json)绑定成品镜像 ID、MiniMax-M2.7 W8A8-QuaRot 权重目录与 8 张物理卡。[用例配置](../testcases/kvclient/TC-02/case.yaml)的 `variant: w8a8` 对应昇腾 W8A8 主模型，两次引擎启动都指定 `--quantization ascend`。容器按逻辑卡号校验 TP8，从本批只读计划生成 `workflow.json`。A2 验收与蓝区运行均从 `kvclient-daily.service` 进入。指定候选的独立调试不计入定时验收。

归档包含 `case.json`、物理卡号、镜像 ID、Wheel 校验值、两次请求与回答、指标快照及引擎日志。通过要求两次回答分别符合参考答案，逐层写入产生新的 FAKE 文件，重启后外部命中且逐层加载完成。UCM 的阶段指标结合原生 ASU 的 FAKE 路径日志确认缓存来源，需要的指标或日志缺失时记录为未完成。

### 从候选 Release 获取 Wheel

设置 `UCM_DAILY_WHEEL_BASE` 为指定候选 Release 的资产目录，例如
`https://github.com/xiaotangyuan528/unified-cache-management/releases/download/kvclient-ascend-0.1.0rc4`。
入口从该目录读取 `wheel-result.json`，下载其中指定的昇腾 ARM64 Python 3.12 FAKE Wheel，并检查版本、SHA-256 和原生库。报告保留制品清单和源码提交。
宿主机使用 `bash scripts/run-a2-docker-daily.sh dsh`，独立链路排障将参数改成 `script`。
DSH workflow 的首个独立任务为 `download`，随后按状态调度安装和用例。源码构建入口保持可用。

已验证 Fork 出包和 Harness 下载校验。候选 kvclient-ascend-0.1.0rc4 的 Actions 运行 48733738148 已通过，实际下载的 Wheel SHA-256 为 8ffc207b033e1e9754292e76b38f6586ae5b99ffe6fa587d6e4056fd9fba8228，三项原生库检查通过。A2 Docker 已下载并安装该 Wheel（运行 6cd46928-b783-4e84-ace4-c02c6a42a65c）。完整回读待配套权重验证。

A2 Docker 上的候选 Wheel 联调使用实际模型目录和镜像。对需要额外初始化的镜像可设置 UCM_ASCEND_INIT=1，并通过 UCM_ENGINE_READY_SECONDS 调整每次模型启动等待。Docker 入口将 HCCL_OP_EXPANSION_MODE、HCCL_BUFFSIZE 和 PYTORCH_NPU_ALLOC_CONF 透传给容器。

临时 TLS 例外仅适用于脚本模式的候选 Wheel 联调。设置 UCM_DAILY_INSECURE_DOWNLOADS=1，同时提供由可信渠道取得的 UCM_DAILY_WHEEL_MANIFEST_SHA256。框架会先验证清单，再验证 Wheel。ARM64 Node 和 wrapt 使用各自固定的 SHA-256。默认路径及 DSH 继续使用正常的 TLS 校验。

当前 TC-02 默认目录为 `/data/models/MiniMax-M2.7-w8a8-QuaRot`，固定 TP8 和专家并行。旧版清单中显式指定的 FP8 仅用于历史复现。2026-12-14，镜像 660ce23a8357 在 A2 使用 8 卡完成 MiniMax-M2.7 FP8 基础推理，返回 HTTP 200 和回答。候选包的逐层写入和重启回读仍需运行确认。

其余首批用例的 Docker 联调步骤、Mooncake 插件准备及通过判据见 [每日核心看护自动化用例](daily-additional-cases.md)。

## 双仓候选包

| 用例 | 下载地址 | 本次 SHA-256 |
| --- | --- | --- |
| TC-01、TC-02、TC-05 | [UCM Wheel 0.1.0rc5](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc5) | ca61686cc534f0f58277624c42d77cb45cdf8651974ce3aa4ac68662e1479f50 |
| TC-03、TC-04 | [Mooncake 插件 0.1.0rc1](https://github.com/xiaotangyuan528/Mooncake/releases/tag/kvclient-mooncake-0.1.0rc1) | e8075a753749c656d432670141db7fdbc8c8a5d9d0bec535d8f3fb6294b821b0 |

### 运行本轮

指定 UCM_DAILY_TIMEOUT 时 DSH 和脚本都会限制整轮编排时长，超时按未完成处理。最终报告与当前运行 ID、退出状态、必要步骤或用例报告不一致时，阶段记为 report-validation。批量退出码见[用例说明](daily-additional-cases.md)。

按[用例配置](daily-additional-cases.md) 准备宿主机和 DSH 环境。Mooncake 镜像需要匹配接口提交的 Store、CANN、推理引擎和 Python 依赖，另需可访问的 Master。插件与 SDK 由每日任务安装，下载必须通过 TLS 校验。

```bash
source examples/kvclient-releases.env
python3 scripts/daily/matrix.py /etc/ucm-daily/cases.json
```

每组通过 scripts/run-a2-docker-daily.sh dsh 进入容器，由 run-daily.sh 读取用例 Connector，生成本轮 workflow.json。DSH 逐步选择任务，dispatch.py 根据 Connector 切换安装任务和交接文件。Mooncake 组不安装 UCM Wheel。安装阶段验证 ABI 入口，运行时校验实际插件的加载路径。报告目录包含 mooncake-result.json、mooncake.sha256、runtime/plugin-files.json、plugin.sha256 和引擎日志。两组分别校验同一个 UCM_DAILY_SDK_SHA，Mooncake 额外校验 UCM_DAILY_MC_SHA。源码不符时阻断该组。

### 手动准备指定版本

自动出包使用[每日入口的主机配置](nightly.md#2-首次安装)。如需手动补发，在有两个 Fork 写权限的构建端运行下面的命令。命令读取一次官方 develop，固定 Mooncake 接口提交。可用 --sdk-sha 指定已知提交，用 --mc-sha 匹配配套运行镜像。以下仅预演。

```bash
python3 scripts/daily/candidates.py --wheel 0.1.0rc10 --plugin 0.1.0rc3
```

追加 --publish 将推送分支和新标签并触发两条 Actions。单仓的分支和标签一起更新，跨仓独立，已有标签不能覆盖。若一侧失败，用新版本号和原 --sdk-sha 单独补发失败的一侧。输出的 export 行仅供手动调试。正式批次会自行读取 develop 并验证候选清单。

### 固定 Mooncake 运行层

[docker/mooncake](../docker/mooncake) 提供待验收的镜像构建模板。先按 [Mooncake 部署指南](https://github.com/ModelEngine-Group/unified-cache-management/blob/develop/kv_semantics/docs/zh/guide/mooncake-deployment.md) 准备 ARM64 基础镜像，预装目标推理引擎、CANN、torch_npu、PyYAML、mooncake-transfer-engine、CMake、Ninja、patchelf、Git 和指南中的系统开发依赖。基础镜像需能访问开发仓和子模块。针对两个引擎分别指定 ENGINE_IMAGE 为基础镜像摘要，LOCAL_IMAGE 为新的本地镜像名。

```bash
source examples/kvclient-releases.env
docker build --build-arg ENGINE_IMAGE="$ENGINE_IMAGE" --build-arg MC_SHA="$UCM_DAILY_MC_SHA" -t "$LOCAL_IMAGE" docker/mooncake
docker image inspect "$LOCAL_IMAGE" --format '{{.Id}}'
```

将生成的镜像 ID 写入对应的用例配置。构建脚本在 _store 扩展旁记录 kvclient-mooncake.commit，安装任务核对该文件、插件清单和预期提交。已有自制镜像须从构建记录确认实际提交并在构建时写入标记。Master 需要单独部署，镜像不自动启动服务。当前未验证目标镜像构建、NPU 运行和 Linux 端插件动态加载。
