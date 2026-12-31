# A2 功能与 AISBench 性能联合看护

2026-12-31 · [每日看护进展](daily-harness-design.md) · [联合工作负载](../testcases/common/performance/prefix90.yaml) · [独立试跑工作负载](../testcases/common/performance/smoke.yaml)

## 范围

性能测试当前适用于 A2 的 TC-02，要求 Script、vLLM-Ascend、DP1、UCM 逐层加载和 KV Client FAKE。框架按这些能力校验计划。FAKE 对象保存在本轮目录，数据不能用于推断真实盘框性能。A5 和 DSH 沿用原功能流程。

普通站点不配置 `tests` 时只跑功能。仅测功能时不检查或调用 AISBench，仅测性能时不加载功能题库和校验器。两项共用制品、资源锁和引擎，分别记录断言和测量结果。

## 日常联合测试

[站点样例](../config/a2-joint-site.json)用于预览。正式启用前要在本机核对模型目录和固定镜像 ID，再把样例的 `tests` 字段加入站点配置。保留原站点的调度、制品策略、资源和凭据。只添加 `"tests": {"TC-02": {}}` 也会默认开启功能和性能，性能场景按外部回读、HBM 排序。

| functional | performance | 动作 |
|---|---|---|
| true | true | 同一批、同一用例、同一套资源。功能与外部回读共享一次引擎重启 |
| true | false | 仅走原功能流程 |
| false | true | 仅运行性能。外部回读需要一次重启，仅测 HBM 时保持同一进程 |
| false | false | 从执行清单移除该用例。整站没有可执行用例时拒绝运行 |

性能可用对象指定 `enabled`、`scenarios`、`workload`、`timeout_seconds`。联合测试的场景可选 `["external"]`、`["hbm"]` 或两者。每个预埋、测量步骤默认各有 600 秒。样例用例的 9,000 秒预算额外增加 2,400 秒，另留 600 秒清理，服务总预算还含等包窗口。

联合测试沿用功能引擎的并发上限，TC-02 默认 `--max-num-seqs 1`，单开性能默认 2。工作负载的 `concurrency` 只控制客户端发请求，不覆盖引擎参数。在 `plan` 中分别查看 `engineMaxNumSeqs` 和 `performance.concurrency`。联合场景的块大小默认 128，显式引擎配置优先。若工作负载的块大小不匹配，预览报错，实际运行保留可执行的原功能计划。两种模式的并发上限可能不同，比较结果前先核对实际启动参数。

```text
下载校验 → 安装 → 启动 → 功能写入 → 外部预埋
→ 重启本轮引擎 → 功能回读 → 外部测量
→ HBM 预埋 → HBM 测量 → 清理和归档
```

按步骤完成顺序串行执行，只有依赖成功的步骤才使用其结果。重启保留 FAKE 对象，清除引擎内缓存。HBM 预埋和测量要求同一进程、连续计数器和文件清单。全程不调用 `/reset_prefix_cache`。

- 功能写入失败时跳过对应回读，条件满足的性能测试继续。预埋失败时保留功能回读。客户端失联时，同一引擎停止接收后续探测，只有计划内重启并核对对象后才可继续。
- 每段单独记录日志范围、前后计数器和文件访问。外部读取必须来自本场景新写入的对象，并同时满足加载字节和逐层证据。已使用的引擎若缺少命中基线、计数器消失或回退，不能用累计值代替增量。
- `prefix90` 使用输入 2,560、输出 512、4 个请求、并发 2、种子 42、块大小 128。每条预埋与测量共享 2,304 个前缀 token。每组总输入 10,240，指定层应命中 9,216，另一层为零。两个测量场景使用互斥的语料行，首块重复时拒绝测量。场景间的延迟差不能直接解读为同一请求的加速比。
- 保留所提供脚本包的独立前缀和分段测量思路。这里调用固定版本的 Prefix Cache 插件，每个预埋请求包含完整长度和独立后缀。脚本包 `perfix.py` 只预埋前缀，两套造数方式存在差异。没有把 Jenkins 的长上下文结果当成基线。

## 独立试跑

通过 `--case TC-02 --perf` 每次选择一个场景，复用现有的取包、预检、资源锁、容器、归档和复核。独立试跑不补包、不发通知、不发布 RC，也不计入 `functionalEvidence`。

| 场景 | 引擎操作 | 计入测量的请求及证据 |
|---|---|---|
| `cold` | 新引擎、新目录，无预埋 | 冷请求无缓存命中，存在本次 FAKE 写入 |
| `hbm` | 预埋后保持原引擎 | 进程和计数器连续，HBM 命中，未读外部对象 |
| `external` | 预埋后仅重启本轮引擎，保留 FAKE 目录 | 引擎已更换，HBM 命中为零，UCM 命中和加载字节增加，观察到读取预埋对象 |

预埋请求只生成一个输出 token，不计入性能统计。每个正式请求有自己配对的预埋请求，首个缓存块在各组间独立。独立试跑的三组共用同一份确定性正式请求。引擎启动耗时单独记录。全量请求采用流式 completions、`--num-warmups 0`，遇到空响应、缺失结束标记、请求失败、长度不符、计数器倒退或命中来源混杂时，保留失败证据。

## 预览与现场准备

从仓库根目录执行离线预览，不启动模型。

```bash
python3 -B daily.py plan --config config/a2-joint-site.json
python3 -B daily.py plan --config config/a2-site.json --case TC-02 --perf external --workload smoke
```

工作负载由 `testcases/common/performance/<名称>.yaml` 定义。独立试跑默认 `smoke` 使用输入 2048、输出 128、预设前缀比例 0.5、4 个请求、并发 2、随机种子 42、块大小 128。输入和输出之和须在引擎长度上限内。前缀必须按块对齐，至少留一个私有块。`hit_rate` 控制造数，实测命中率另行报告。截图中约 64K 输入、512 输出和 15 个样本的负载超出当前 TC-02 的 4096 上限。

在隔离试跑站点准备固定 ID 的成品镜像。AISBench 及语料随镜像预装，执行时只访问容器内的服务，无需在线安装。显式执行 `check` 会严格核对已启用的性能依赖。实际运行时，仅性能模式缺客户端会被预检拦截。双开时允许功能继续，缺客户端的性能项记未完成。

| 镜像内路径 | 内容 |
|---|---|
| `/opt/kvclient-aisbench/benchmark` | [AISBench 源码](https://github.com/AISBench/benchmark/tree/637bf6a9442fb3bbfa988cfd2c1a29b6c6e8be7b)，保留 `plugins/prefix_cache` |
| `/opt/kvclient-aisbench/venv/bin/python` | 专用解释器。从上述目录和插件目录以 editable 方式安装客户端和插件，并安装 runtime、api 和 extra 依赖 |
| `/opt/kvclient-aisbench/gsm8k.jsonl` | [GSM8K test.jsonl 原始文件](https://github.com/openai/grade-school-math/blob/3101c7d5072418e28b9008a6636bde82a006892c/grade_school_math/data/test.jsonl)，SHA-256 为 `3730d312f6e3440559ace48831e51066acaca737f6eabec99bccb9e4b3c39d14` |

本地回环使用 Python 3.12、AISBench 3.1.0、prefix_cache 0.5.0、transformers 4.57.6、tokenizers 0.22.2、datasets 3.6.0、pyarrow 20.0.0。A2 ARM64 的依赖组合和真实模型分词器仍需现场验证。

在已配置好模型、镜像和本机环境的试跑站点，`check` 和 `run` 读取 `/etc/ucm-daily/nightly.json`。先预检，再逐条运行。每次保存 `BATCH_REPORT` 中对应的批次号，按批次复核。比较期间固定同一份 Wheel 和镜像，尽量独占设备。

```bash
python3 -B daily.py check --case TC-02 --perf external
python3 -B daily.py run --case TC-02 --perf cold
python3 -B daily.py run --case TC-02 --perf hbm
python3 -B daily.py run --case TC-02 --perf external
python3 -B daily.py report --batch 'batch.<本轮批次号>' --verify
```

## 结果判读

查看整批时先核对 `executionOrder`、`caseStatus`、`serviceExitCode`、`resourcesReleased` 以及每个用例的 `testStatus`。归档复核 `status=verified` 表示记录可验证，失败批次也可能有完整记录。所有启用项通过、批次成功、服务退出码为 0 且资源释放证据齐全，才能判本轮成功。

- 计划阶段有启用项无法执行时，查看该用例的 `testIssues` 和 `testStatus`。例如性能工作负载缺失，功能工作流成功时保留 `processExit=0` 和 `workflowStatus=passed`，该用例仍为 `incomplete`、`exitCode=2`。若功能题库缺失，具备条件的性能项仍可执行，功能项记未完成。模型、设备或引擎等共同条件不满足时，两项都不能继续。
- 联合模式下，`performanceEvidence.TC-02.external` 和 `performanceEvidence.TC-02.hbm` 分开保存通过的测量。失败或中断的子项不能抹掉已验证的功能或另一组测量。功能失败或关闭时不得计入功能放行。
- `daily.py report --batch <批次号> --verify --service` 对定时任务还要核对服务和定时凭据。正式站点有用例只测性能时，该用例的所有计划测量都要通过且能逐项复核。服务可报告 `result=passed`，同时 `service.functionalStatus` 标明 `disabled`（全批未测功能）或 `partial`（部分用例未测功能）。缺测、试跑或缺少定时证据不能凭性能结果通过正式服务复核。纯功能站点保留原有输出字段。
- 仅性能通过的用例没有 `functionalEvidence`，不能满足功能验收或 RC 放行。站点功能验收入口仍会返回 `functional-test-disabled`。
- 独立试跑还应核对 `trial=true`，结果直接位于 `performanceEvidence.TC-02`。冷请求、HBM 和外部回读的 `comparisonKey` 必须一致才适合横向比较。该摘要涵盖请求与预埋计划、模型、设备、运行环境、引擎参数及制品。

- `latencyMs` 给出 TTFT、TPOT、E2EL 和 ITL 的平均值、P90 和 P99。少量请求仅用于检查链路，不设性能放行阈值。 固定输出长度下检查 TTFT、TPOT、E2EL 均值是否大于零，并按客户端舍入精度核对三者关系。
- `throughput` 使用整轮的请求吞吐量、输出 token 吞吐量和总 token 吞吐量。`meanRequestOutputTokensPerSecond` 单列每请求输出速率的平均值。 按时长、请求数和 token 总量反算吞吐区间。`totalTokensPerSecondPerNpu` 以总吞吐除以参与卡数。
- `cache` 中的 `hbmHitRate`、`ucmHitRate` 和 `totalHitRate` 使用同一窗口的 UCM 查询 token 增量作分母。必须覆盖全部输入 token。实际读取还要结合进程、加载字节和文件访问记录判断。 `vllmTokens` 另记 vLLM 的 prompt、HBM 和 external 计数，存在时须与 UCM 一致，缺失保留为空。
- 每轮 `output/aisbench/` 保存场景、输入清单、请求、客户端日志和性能结果。`output/perf_seed/`（有预埋时）及 `output/perf_measure/` 保存前后指标、文件清单、观测和断言。复核从原始证据重算。 联合运行按场景分子目录，第二组预埋和测量步骤带 `_2` 后缀。

## 独立试跑记录

基于框架 `c5f5f47`，在 Linux x86 CPU 环境实跑 Script 控制器、[AISBench Prefix Cache 客户端](https://ais-bench-benchmark.readthedocs.io/zh-cn/latest/advanced_tutorials/prefix_cache.html)及归档证据复核。取包、安装、分词器、推理服务、计数器和缓存内容使用测试替身。三组共 12 次正式请求和 8 次预埋，比较摘要前缀均为 `9a17012d78dc`。回环中构造的命中比例不能用作设备性能数据。

| 场景 | 回环运行 ID |
|---|---|
| cold | `38dd5f8f-d7d5-4cce-b700-7e4d505c4ad7` |
| hbm | `fd293e97-f756-49f0-8c90-30fd3399f379` |
| external | `e9694df6-826c-41f9-81c4-e79943c816c3` |

## 联合模拟记录

2026-12-29，基于 `c5f5f47` 的离线 Script 候选。Linux x86 CPU 实际执行看护入口、选包与校验、pip 跨平台安装、步骤控制、进程重启、AISBench 客户端、失败分流和归档复核。定时事件、GitHub、容器设备、推理服务、分词器及缓存指标由隔离环境模拟。未在 x86 上加载 ARM64 原生库，未触发远端构建、发布或真实通知。

| 证据索引 | 验证内容 |
|---|---|
| `batch.tpqo09wx`，TC-02 `f64a4ab9-048b-4dc2-aa64-6a1497cbc5a4` | 出包侧固定接口 `5c4d9100`，模拟缺包、一次派发、在建、发布，再自动选中 A2 合成样本。TC-01 至 TC-04 共 28 步，四组功能和资源释放通过，TC-02 单次重启。两段各 4 条预埋、4 条正式请求 |
| `batch.9bl9gx83` | 回放已保存的 A2 真实 001 附件及 Mooncake 0.1.0rc4。模拟端点完成四组回归 |
| `batch.efa7ezjz`、`batch.03imv58r` | 性能预埋超时、客户端缺失。功能回读通过，批次未完成，退出码 2 |
| `batch.yhq8lobt` | 功能回答错误，外部测量仍可完成，批次失败，退出码 1 |
| `batch.5c5kcq2_` | 仅性能开关，8 步通过，未发送功能请求，`functionalEvidence` 为空 |
| 独立复验 `2fc1c618` | 另一套模拟器验证正常双开，拦截虚报吞吐、缺失基线、指标接口 503 后错误归因、全零或相互矛盾的耗时，以及 36 组归档修改 |

双机型出包联验复用 `5c4d9100` 接口与离线附件，A2、A5 各回放 16 种情况，覆盖在建、丢失回执、较新构建失败、跨日和附件损坏。合成 Wheel 的初版样本缺少 `Wheel-Version`，pip 拒绝安装。出包侧只修订了测试数据并重算关联摘要。修订样本从选包到安装和最终归档摘要一致。没有改动构建工作流。

回归入口为 [独立试跑](../tests/test_aisbench.py)、[联合执行和验收](../tests/test_joint_checks.py) 与 `bash scripts/check-daily-offline.sh --dsh`。现场仍要核对 A2 镜像依赖、模型分词、显存、UCM 与 vLLM 计数器、真实时延、定时证据和进程清理。

## 一期回归记录

2026-12-31，使用 Linux x86 CPU 和 A2 Script 站点样例。模拟定时事件按 `kvclient-daily.service` 的入口调用 `scripts/daily/nightly.py`。实际运行选包校验、跨平台安装、任务控制、进程重启、AISBench 客户端和归档复核。GitHub 使用离线样本，设备、容器运行信息、分词器、推理响应和缓存指标均为模拟。这里没有现场 NPU、真实盘框或系统定时器的验收结论。

| 场景 | 本地批次 | 核对结果 |
|---|---|---|
| 纯功能对照 | `12cb6d7` 的 `batch.dmqab18c` 与 `12c7c19` 的 `batch.v18rjlao` | TC-01 → TC-02 → TC-03 → TC-04 共 24 步、39 项断言通过。制品与计划摘要一致，排除端口和会话目录后启动命令一致 |
| TC-02 双开 | `12c7c19` 的 `batch.8p2m4g2n`，TC-02 运行 ID 为 `79dfc535-dfc5-405b-b6ea-df8422f4ef03` | 四组共 28 步，功能断言与对照一致。TC-02 仅重启一次，外部回读和 HBM 各 4 个测量请求通过 |
| TC-02 工作负载文件缺失 | `0077be6` 的 `batch.i2xe4gjq` | 四组功能仍通过，TC-02 性能未完成，批次退出 2，归档可复核 |
| TC-02 客户端缺失、预埋超时 | 开发回放 `batch.7ka0hanu`、`batch.y_4bcizu` | 功能写入和回读通过，性能未完成，资源释放可复核，批次退出 2 |
| TC-02 仅性能 | 开发回放 `batch.lz66l8y2` | 8 步通过，未执行功能写入或回读，功能证据为空 |

[分项回归](../tests/test_daily_components.py)覆盖开关、依赖、引擎参数、故障隔离、资源清理和服务凭据。对照 A2、A5 和单镜像样例的 Script 与 DSH 计划，未配置性能和显式关闭性能时，18 份功能计划及 36 条启动命令均与基线一致。运行 `bash scripts/check-daily-offline.sh --dsh` 通过 734 项 Python 和 17 项 Node 测试。DSH 仅在本地回环验证 TC-02 和 TC-06 逐步决策，未使用真实网关。

在隔离环境将 `12c7c19` 与 A2 资源保护提交 `cfd5a29` 做合并预览，无代码冲突。同一离线套件通过 750 项 Python 和 17 项 Node 测试，未合入其他分支。

## 合入前独立复验

2026-12-31，对照 `12cb6d7` 与候选 `68b454f`，沿用上面的 Linux x86 CPU 模拟边界。离线套件通过 734 项 Python、17 项 Node 测试，另外 16 项 Docker 测试通过。核对四组用例的 243 种开关组合，242 种生成有序计划，整批全关时拒绝执行。

| A2 Script 回放 | 本地批次 | 结果 |
|---|---|---|
| 旧格式 Wheel，四组纯功能 | `batch.i_qx86x9`、`batch.9jm4x77h` | 计划和制品摘要一致，两次均通过 39 项断言 |
| 十包格式，TC-02 双开 | `batch.r6wjvdci`，TC-02 运行 ID 为 `872782a0-f271-4167-acc5-8c4c78409f3e` | 四组功能通过。一次重启，外部回读与 HBM 各 4 个测量请求通过 |
| TC-02 回答错误 | `batch.ya7iqamn` | 保留两项性能结果，TC-03、TC-04 继续执行，整批失败并退出 1 |
| TC-02 功能题库缺失 | `batch.x02l_da_` | 两项性能测量完成，功能未完成，退出 2 |
| 旧版纯功能及联合归档 | `batch.cutc7owx`、`batch.y0bjafps` | 新旧版复核结论一致。改动回读断言后拒绝通过，恢复原记录后再次通过 |

独立复验时发现，Python 3.12 解析性能配置或其父目录的循环软链接会抛出异常，四组用例都无法启动。`3f8a6d8` 在公共路径检查处将其归为配置错误。修订后通过 735 项 Python、17 项 Node、16 项 Docker 测试以及 DSH 本地逐步回环。

- 纯功能 `batch._s59xv1k` 与联合 `batch.aji9vlrj` 分别完成 24 步和 28 步，均通过 39 项功能断言。联合测试中 TC-02 的运行 ID 为 `dfc4813b-cff9-4249-88db-368fbf52e475`，只重启一次，外部回读和 HBM 各 4 个测量请求通过。
- 文件循环 `batch.mtxc3lha` 与目录循环 `batch.pvtljn_w` 的计划预览都报错。模拟定时执行保留四组功能，39 项断言通过，四组资源均已释放。仅 TC-02 性能未完成，归档复核通过，整批退出 2。

另一套断网 CPU 环境对 `3f8a6d8` 做了独立复验，使用模拟 AISBench 客户端。纯功能 `batch.fs4mbxs4` 和联合 `batch.o5r5pi5_` 通过。文件循环 `batch.o9yw5rt3`、目录循环 `batch.tvt6rglc` 均保留四组功能且未获服务放行。关闭性能后 `batch.t87hjbwi` 全部通过。TC-02 仅开性能且目录异常时，`batch.l9le5bep` 仅拒绝 TC-02，另外三组通过。
