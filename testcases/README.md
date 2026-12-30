# 每日核心看护用例

没有指派表或显式站点清单时，每天按 [kvclient/suite.yaml](kvclient/suite.yaml) 的 `enabled_cases` 运行。通用套件默认只启用 TC-02。[A2](../config/a2-site.json) 和 [A5](../config/sites/a5-daily.json) 正式清单都指派 TC-01 → TC-02 → TC-03 → TC-04。目录下其他用例保留供单独验证。首批五组都要求走 KV Client 和 FAKE 存储后端。

| 编号 | 推理引擎 | Connector | 模型 | 缓存方式 | 运行与验证 |
|---|---|---|---|---|---|
| TC-01 | vLLM-Ascend | UCM | DeepSeek-V4.1-Flash | 整 Block | [用例](kvclient/TC-01/README.md) · [配置](kvclient/TC-01/case.yaml) |
| TC-02 | vLLM-Ascend | UCM | MiniMax-M2.7 | 逐层 | [用例](kvclient/TC-02/README.md) · [配置](kvclient/TC-02/case.yaml) |
| TC-03 | vLLM-Ascend | Mooncake | GLM-5.3-Flash | 逐层 | [用例](kvclient/TC-03/README.md) · [配置](kvclient/TC-03/case.yaml) |
| TC-04 | SGLang | Mooncake | DeepSeek-V4.1-Flash | 整 Block | [用例](kvclient/TC-04/README.md) · [配置](kvclient/TC-04/case.yaml) |
| TC-05 | SGLang | UCM | GLM-5.3 | 集中写入、逐层加载 | [用例](kvclient/TC-05/README.md) · [配置](kvclient/TC-05/case.yaml) |

## 在不改变定时任务的情况下验证新用例

从已部署仓库根目录运行，默认按已安装的站点清单执行。单次联调也沿用站点的镜像、模型、编排模式和卡策略。

| 目的 | 命令 | 结果 |
|---|---|---|
| 对照每日计划和全部用例 | `python3 daily.py plan --all` | 离线查看 `scheduledCases`。每组的 `imagePinConfigured` 只表示填写了固定 ID，镜像内容由预检核对。 |
| 核对已有资源 | `python3 daily.py check --all` | 检查模型、镜像、候选清单和相关依赖。缺项按用例报告。预检会探测环境，未发起模型推理。 |
| 试跑一组 | `python3 daily.py run --case TC-01` | 替换为目标编号。仅本轮执行，不修改每日清单，不计入正式验收。没有 `run --all` 入口。 |
| 使用本机 Mooncake Master | `bash deploy/daily/run-master.sh --case TC-03` | 为 TC-03 或 TC-04 选择匹配镜像。仅在没有可用 Master 且配置为本机时单独开终端运行。预检、试跑和重启回读期间保持服务可用。 |

首次部署可在 `nightly.json` 中把 `test_root` 指向单独维护的完整 `testcases` 目录副本。已有站点也可在服务空闲时复制整个目录后配置绝对路径，再用 `daily.py plan` 核对。该目录可以包含可执行断言，须由可信维护者控制写权限。使用外部目录后，升级时自行核对副本与仓库的变更。

试跑通过后，只改生效的清单。使用指派表的机器改目标行的 `cases`，显式选择用例的站点改站点 `enabled_cases`，继承默认值时改 `kvclient/suite.yaml` 的 `enabled_cases`。用 `python3 daily.py plan` 核对次序和模式。用例需要新的模型、引擎或 Master 时，先补齐站点资源。RC 放行清单独立维护。详见[变更与回退对照](../docs/daily-decoupling-review.md#从定时触发到验收的变更范围)。

## 按环境指定用例资源

[引擎与环境绑定](../environments/bindings.yaml) 按引擎、模型、权重类型和并行度选择镜像别名与调优配置。[A2 环境](../environments/a2.yaml) 和 [A5 环境](../environments/a5.yaml) 各自选择参数，同规格用例自动复用。原有的 `image` 与 `resource_profiles` 写法保留兼容。vLLM 使用 `gpu_memory_utilization`，SGLang 使用 `mem_fraction_static`。站点显式覆盖的比例优先。用例只能提高空闲显存下限，设备编号和独占策略由站点控制。`launch_env` 仅允许[配置白名单](../tasks/daily/npu_policy.py)中的昇腾初始化、通信和内存分配参数。首次启动与重启必须使用相同预算。

## 一份清单指派到不同站点

站点 JSON 可写 `{"version":2,"environment":"a2","assignments_file":"examples/assignments.yaml"}`。文件路径相对仓库的 `config/`，也可填写本机受信文件的绝对路径。示例见 [指派表](../config/examples/assignments.yaml)。也可在站点配置中内嵌 `assignments`。每个站点只执行匹配本机的一行，镜像 ID、权重挂载、可用设备和凭据单独设置。

- 同型号有多台机器时，在每行和站点配置中都写唯一的 `station` 名。环境也必须匹配。没有匹配、重复指派、策略与显式 `mode` 冲突都会停止。
- 只有一台机器时可直接在站点指定 `enabled_cases` 和 `mode`。不要同时配置指派表。两者都未指定用例时才使用套件清单。
- 首次部署可用 `install.py --case TC-02` 为单镜像站点固定单组，或用 `--site` 指定多组。共享同一 Wheel 的多组可固定同一候选版本。临时 `daily.py run --case` 只改本轮选择，不改每日指派。
- 查看预览中的 `assignment`、`scheduledCases` 与 `enabledCases` 核对策略、每日和本次数量。每批的 `instances` 记录用例、策略、运行环境、设备、显存下限与计划摘要。

## 先看计划，再跑服务

从仓库根目录执行。离线部署包自带 YAML 解析器。源码开发环境需要 Python 3.9+ 和 [PyYAML](../requirements-daily.txt)。

```bash
python3 scripts/daily/nightly.py --plan
```

该命令只解析配置，列出用例执行顺序、制品来源、步骤、验收项及摘要。不会联网、占卡、启动容器或发消息。`errors` 列出启用项的错误，`inactiveErrors` 单列未启用草稿的问题。`missingReleaseCases` 标明未纳入本批的发布必选组。

跨环境时逐组核对 `resourceProfile`（实际配置文件）、`imageId`（固定镜像）、`variant` 和 `weightFormat`（权重规格和附加格式约束）、`transferMode` 与 `evidenceCollector`（传输方式和取证路径）。未声明附加格式时 `weightFormat` 为空。即使同为整 Block，SGLang 的 `hicache` 与 `direct_prefetch` 也要分别验收。

用例显式声明的参数必须与最终配置一致。允许环境分别设置专家并行时，旧套件需去掉 `case.yaml` 中写死的 `expert_parallel`，保留套件默认值并重新预览。若用例明确要求某个值，保留该要求并选择相符的环境。A5 设置了 `require_bound_profiles: true`，命中绑定后缺少配置会给该组报错。没有匹配绑定的新模型仍可使用引擎默认配置。

已部署的 Linux 主机可以用站点配置查看实际计划，按[部署说明](../docs/nightly.md)预检后再手工触发同一个正式服务。

```bash
cd /opt/inference-regression
python3 scripts/daily/nightly.py /etc/ucm-daily/nightly.json --plan
systemctl start kvclient-daily.service
```

最后一行会使用已分配的设备、选包并启动固定镜像，按生效的 `mode` 或 `strategy` 走 Script 或 DSH，按站点策略通知。手动触发不能证明凌晨定时器工作正常。`deploy/daily/tc02.sh` 专用于 TC-02 单组验收，多组执行沿用上面的通用服务。

## 新增一条使用已有能力的用例

以复用 MiniMax 模型和 UCM 逐层模式为例。

1. 复制 `kvclient/TC-02/` 到同一套件的新目录，如 `kvclient/TC-06/`。修改 `case.yaml` 的 `id`，同步编写同目录 `README.md`。编号由 `TC-` 和 2 至 6 位数字组成，必须和目录一致，在所选套件间唯一。
2. 按需调整模型别名、并行参数、测试数据、场景和检查项。镜像引用 `image` 别名。物理卡、主机路径和凭据分别由环境与站点提供。已有模型与镜像可以直接复用。
3. 默认继承[公共场景](common/scenarios/cache_restart_readback.yaml)与[问答材料](common/datasets/workshop.json)。要换题，可复制问答文件为同目录 `data.json`，设置 `dataset: local`，修改事实、问题以及可接受的答案列表。要组合不同步骤，在 `common/scenarios/` 新增场景并用 `scenario` 引用文件名，不带扩展名。
4. 先用 `python3 daily.py plan --case TC-06` 检查。独立试跑可用 `python3 daily.py run --case TC-06`，会使用站点资源。验证完成后再将编号写入目标清单。只增加目录不会自动运行。
5. 停用时只移除清单中的编号。删除时再移除对应目录，保留其他用例依赖的共享文件。清单不能为空。删除必选组会让 [RC 发布门禁](../config/release.yaml) 缺项，不能缩减发布要求。

例子中的清单按 TC-02、TC-06 顺序串行运行。实际修改时保留套件已有的 `defaults`。

```yaml
enabled_cases: [TC-02, TC-06]
```

## 如何调整步骤与验收条件

| 需求 | 修改位置 | 行为 |
|---|---|---|
| 仅写入或同引擎回读 | 选择 [cache_write](common/scenarios/cache_write.yaml) 或 [cache_same_engine](common/scenarios/cache_same_engine.yaml) | 仅写入时去掉 readback 断言和阈值。同引擎回读仍要求外部命中和实际读文件，本地命中不算通过。两种诊断场景都不能代替 RC 的重启回读。 |
| 复用现有步骤 | `case.yaml` 的 `scenario` | 由框架补齐 `download` 和 `install`，DSH 每次选择一个任务。缓存重启场景保留 `start → write → restart → readback` |
| 单独记录引擎健康检查 | 公共场景的 `steps` | `start` 后可加 `health`，`restart` 后可加 `health_after_restart`。它们分别形成独立任务和决策 |
| 模型回答 | 数据集 `accepted_answers` | 分别检查首次和回读的最终回答。去掉思考段，做 Unicode、大小写、空白及末尾句号等规范化，再和候选答案完整匹配。两次措辞可不同 |
| 读写证据 | `acceptance.write` 和 `acceptance.readback` | 与公共要求合并。适配器会检查引擎、Connector 和缓存模式所需的最小证据，漏项或拼错会在规划时报错 |
| 增加指标门槛 | `minimum_deltas` | 按单次请求前后计数器增量判定。缺指标记未完成，已取得且低于门槛记失败 |
| 增加业务断言 | 同目录 `verify.py` 和 `verifier: verify.py` | 回读后新增一个 `verify` 任务。附加断言只能收紧通过条件 |
| 调整用卡 | `npu_count` 和 `tensor_parallel_size` | TP × DP 必须等于用卡数，DP 默认 1。使用站点分配的前 N 张卡，未指定用卡数和 TP 时使用全部分配卡。预检仍要确认空闲和显存 |
| 调整用时 | `runtime` | 仅允许覆盖 `port`、`ready_seconds`、`timeout_seconds`。其他资源和凭据不能通过用例覆盖 |

下例仅演示配置格式，未给首批用例设定新的指标阈值。

```yaml
dataset: local
runtime:
  ready_seconds: 2400
minimum_deltas:
  readback:
    external_hit: 128
verifier: verify.py
```

自定义程序在用例 Docker 内由 Python 独立子进程运行，标准输入为 JSON，包含 `case_id` 和 `write`、`readback` 两组材料。每组含 `request`、`response-1`、`observations`、`io`、`test-report`。程序退出码为 0 时输出一个 JSON 布尔值。`true` 通过，`false` 业务失败。输出格式错误、异常退出、30 秒超时或脚本被替换均记未完成。以下示例检查两次请求是否完全相同。

```python
import json
import sys

data = json.load(sys.stdin)
print(json.dumps(data["write"]["request"] == data["readback"]["request"]))
```

只使用已评审的仓库脚本。加载器禁止在 YAML 中指定任意命令。校验进程清空继承环境并使用独立临时目录，仍需信任用例代码。

## 重复步骤和多题用例

新组可在 `case.yaml` 选择 `scenario: cache_two_restarts` 和 `dataset: workshop_bank`，分别复用[两次重启场景](common/scenarios/cache_two_restarts.yaml)和[两题示例](common/datasets/workshop_bank.json)。示例没有加入日常清单。

- 用有序列表组合动作。框架为第二次调用生成 `restart_2`、`readback_2` 等独立 ID。一个场景最多 13 个动作，含可选的末尾 `verify`。加上下载、安装和结束决策后不超过现有 DSH 的 16 次决策上限。
- 服务启动后可用 `request` 独立检查回答。缓存场景仍须写入，每次重启后须完成回读。完成一次回读可再写入新前缀，也可 `stop` 后重新 `start`。每次回读只认最近一次成功写入的请求与 FAKE 对象。新引擎有独立日志。
- 旧单题文件继续有效。多题文件用 `questions` 数组保存 1 到 32 题，每题带唯一的 `id`。默认 `normalized` 先规范化再匹配，`exact` 只去掉首尾空白，`integer` 要求整个答案为整数。按参考答案判分，每一题的回答和所需缓存断言都通过才算该步骤通过。
- 分题材料在 `output/<步骤>/questions/<题号>/`。最终校验程序按步骤 ID 读取材料，第二次回读使用 `data["readback_2"]`。宿主机复核每题原始回答、请求与对象来源，缺少独立证据时不予放行。

## 结果去哪里看

- `batch.*/summary.json` 提供启用范围、失败阶段、各组运行 ID、报告路径、通知与发布结论。
- `batch.*/plans/<编号>/case.json` 固定本批用例、问答、执行图和判据。可选脚本与其摘要随计划留存。
- `daily-dsh.*/case.json` 是在容器内解析的实际模型和设备参数，`workflow.json` 是实际加载的步骤。对应运行 ID 目录的 `decision-*.json`、步骤结果和 `output/` 下的业务报告用于复核。

新增引擎或 Connector、全新的动作、不同的设备运行方式可能需要新增适配器或固定镜像。详见[框架设计](../docs/daily-harness-design.md)。
