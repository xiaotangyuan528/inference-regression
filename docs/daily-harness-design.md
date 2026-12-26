# 核心功能每日构建守护 Harness 方案与进展

更新于 2026-12-26 · [用例清单与接入规范](../testcases/README.md) · [A2 部署与验收](nightly.md) · [A5 联调记录](tc02-a5-trial.md) · [其余四组的 A2 权重选择](a2-model-feasibility.md) · [历史验证记录](daily-evidence-history.md) · [框架解耦审查与实施清单](daily-decoupling-review.md)

## 01 目标与当前进展

### 2026-12-26　TC-05 在 A5 用 DeepSeek 做独立对照

GLM-5.3 的试跑 `batch.z8pyqz1a`（运行 `50f9159b-c24f-4052-8411-b92fdd556ba0`）在首次启动时停止。
SGLang 的单池组装逻辑拒绝了 `NPUMLATokenToKVPool`，尚未执行 KVClient 写入。
保留 `kvclient/TC-05` 的原定义。独立套件 [sglang-direct](../testcases/sglang-direct/TC-05/case.yaml)
复用已有的 DeepSeek-V4.1-Flash 权重、TC-05 的 SGLang 成品镜像和当天的 A5 Nightly Wheel。
参考 [UCM 的多池验证](https://github.com/ModelEngine-Group/unified-cache-management/pull/1979)，本轮使用站点已验证的 SGLang 基础版本，具体版本和硬件以本次试跑为准。

打包用 `scripts/daily/package_trial.py --case TC-05 --suite sglang-direct --environment a5 --pyyaml .daily-deps/pyyaml.zip --output run-tc05.pyz`。
独立包在新目录内生成站点配置。`manual_trial.py` 通过 `nightly.py --case TC-05 --shared --trial-github-clock`
进入 Docker 宿主机入口，再由容器内的 Script 执行下载、安装、启动、写入、重启和回读。原套件和正式定时服务不变。
用试跑目录的 `python3 -IB app/daily.py report --verify --archive "$PWD/reports/ucm-daily"` 复核归档。

保留 UCM Direct Linker 集中写入、重启后逐层回读、FAKE 对象、外部命中和答案检查。
启用 Attention DP 时，按实际参与本次请求的每个副本检查其全部本地 TP rank 的 40 层回读完成事件，禁止跨副本拼接。
离线回归已通过。A5 实机结果待核对。该对照不能用于验收 GLM-5.3、实际外存传输或 DSH。

### 2026-12-26　TC-04 在 A5 首次独立通过

独立分支 [`aab0e2c3a207`](https://github.com/xiaotangyuan528/inference-regression/commit/aab0e2c3a20773eff693bdf9a4e1ca214f0f4a47) 的 [`batch.db2x4gsb`](a5-trials.md#tc-04-的-a5-首轮通过记录) 已复核。运行 `c62ff361-899e-46a3-a734-f6ffc17674f4` 复用成品 `540e82f841f3` 和 Mooncake FAKE 插件 `0.1.0rc4`。SGLang 八卡启动、写入 4/4、重启回读 5/5 及资源释放均通过。六步合计 700.160 秒。

`run-tc04.pyz` 经 `manual_trial.py`、`nightly.py` 进入 Docker 和 Script 任务。未调用 DSH 网关，未修改正式站点、定时器或主分支。正式顺序为 TC-01 → TC-02 → TC-03。TC-04 在正式接入前仍需同一镜像独立复跑。

### 2026-12-26　A5 MoE 通信窗口复核

独立试跑 `batch.fpj9x77p` 的成品镜像为 `sha256:540e82f841f3124cd5a7aa42c2dc859ef54e82ce9a7edef8b862e201f44ee106`。单卡读取显存、SGLang 算子和 Triton NPU 初始化已通过。运行 `99816055-8acd-4aba-97af-367e61725e2b` 在图捕获时经 `AscendOpsDispatcher._dispatch_mc2` 调用 `npu_moe_distribute_dispatch_v2`，在 `write-engine.log` 第 674 至 676 行报告 `561002 / EZ1008 / Get WinSize failed`。尚未进入缓存读写。

[固定版本的 SGLang](https://github.com/sgl-project/sglang/blob/85f2e2f5552ac1785e808153ae9009f10fe47f7c/python/sglang/srt/distributed/parallel_state.py#L133-L160)优先从 `DEEPEP_HCCL_BUFFSIZE` 取得 MoE 组的缓冲区设置，NPU 上[单独建 EP 组](https://github.com/sgl-project/sglang/blob/85f2e2f5552ac1785e808153ae9009f10fe47f7c/python/sglang/srt/distributed/parallel_state.py#L3273-L3301)。原配置仅设置 `HCCL_BUFFSIZE=256`。参照[官方 A5 V4.1 示例](https://github.com/sgl-project/sglang/blob/85f2e2f5552ac1785e808153ae9009f10fe47f7c/docs/docs/hardware-platforms/ascend-npus/model-deployment/tutorials/deepseek_v4.1_flash.mdx#L297-L335)单独设置 MoE 组为 1800 MB。保留全局缓冲区、TP8、EP8、`ascend_ops` 与相同镜像。该值来自不同通信后端的上游示例，本次已在 `ascend_ops` 八卡环境验证。通过模型配置和通用启动环境传入，未改上游库和正式站点。

[独立试跑启动包](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc04-a5-20261226.1/run-tc04.pyz)固定提交 [`aab0e2c3a207`](https://github.com/xiaotangyuan528/inference-regression/commit/aab0e2c3a20773eff693bdf9a4e1ca214f0f4a47)。启动包与清单均已从公开地址下载并核对，详见[命令与摘要](a5-trials.md)。Linux 离线通过 529 项 Python、17 项 Node 测试，以及 Script 和 DSH 本地回环。另在隔离环境用启动包和 rc4 插件、模拟 Docker 与推理核对两次启动和 `daily.py report --verify`，检查到通信配置按模型传入。真实八卡结果见上方首轮记录。

### 2026-12-26　SGLang 镜像与 Triton 运行时预检

A5 独立 Script 批次 `batch.4ej0kyim` 使用框架 `7359fe09dba3` 和成品 `056056fd6858`。运行 `202c045d-49fa-4e8f-9741-3a9733a3a933` 的单卡探测、Ascend Ops 导入、下载和安装成功。图捕获时 Triton Ascend 3.6.0.post3 用 C++17 编译运行时扩展，PyTorch 2.15 的 ATen 头文件要求 C++20。首次启动 274.38 秒后退出，未执行缓存写入。详见[现场证据与新候选](a5-trials.md#triton-运行时编译)。

在 A5 的 SGLang 引擎配置统一选择 950 P250 `20261224`。TC-04 和 TC-05 各自重建成品，保留镜像入口、MoE 策略和业务判据。独立试跑根据引擎声明在单卡冷缓存下查询 Triton 设备目标，实际编译加载 NPU 扩展。未通过时在加载权重前退出。仅构建镜像仍不占卡。该镜像调整只作用于试跑分支。

Linux 离线回归通过 528 项 Python 和 17 项 Node 测试，Script 回环执行 11 步，DSH 两组本地回环分别完成 7 和 12 次决策。单卡检查不覆盖八卡通信、图捕获和缓存读写。后续 TC-04 已完成 A5 端到端验证，TC-05 仍待验证。

[独立试跑版 20261226.1](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261226.1) 固定框架 [`55749169a252`](https://github.com/xiaotangyuan528/inference-regression/commit/55749169a252e8f4c453989e3ce690c4148c80c2)。从公开地址重新下载并核对了 4 份启动包和 SHA-256 清单。Linux 隔离环境完成 40 个启动包场景，覆盖新建和复用镜像。批量准备在任一组下载失败时仍能完成另一组。A5 现场的 `kvclient-sg-base-1224.service` 已校验并导入 22 层 ARM64 镜像 `9991f8099c5b`。当时另有任务运行，单卡编译检查被跳过。下一步使用[独立试跑命令](a5-trials.md#a5-上从单卡检查到完整试跑)，从基础镜像开始检查。

**与组装分支的离线兼容性**　在隔离的 Linux 临时副本里，以 [组装分支 `75df695`](https://github.com/xiaotangyuan528/inference-regression/commit/75df6956592c6bfbd58351659a27a41cd18a056c) 为底，预演 [`56ec0a1` 到 `071c088` 的代码、配置和测试差异](https://github.com/xiaotangyuan528/inference-regression/compare/56ec0a151aae2b58be84b5d3a17059193b12de71...071c088fc8c7b3242ca22f2349ebc32e0cc0a5c7)。`scripts/daily/manual_trial.py` 的导入处需同时保留 `workspace`、`ENGINES` 和 `device_requirements`。预览仍为 Script，顺序 TC-02 → TC-01 → TC-03，TC-04 和 TC-05 均未启用。`scripts/check-daily-offline.sh --dsh` 通过 627 项 Python 和 17 项 Node 测试，Script 回环和两组 DSH 回环均通过。此次预演没有合并分支或更新站点。

### 2026-12-25　SGLang 昇腾 MoE 通信与单卡预检

A5 独立 Script 批次 `batch.any1vi7x` 的运行 `09c13eac-3fcb-4da9-817b-31978451ed27` 在首次启动中断。已进入语言模型的 MoE 初始化，首个异常是 `ModuleNotFoundError: No module named 'deep_ep'`。镜像 `056056fd6858` 和 Mooncake 插件保持不变。详见[批次证据和后端选择](a5-trials.md#moe-通信后端与镜像依赖)。

SGLang 适配器允许在环境配置指定原生 `ascend_ops`。单卡预检按后端加载实际依赖。A5 DeepSeek 配置保留 TP8、EP8、注意力 DP8、纯文本加载、DSpark 和 Mooncake Direct Linker。使用固定基础镜像内的源码和公开模型配置，模拟进程组并核对了 Script 与 DSH 的参数、DSpark 检查、专家分配及后端选择。八卡通信和读写已由上方首轮试跑核实。

**历史试跑版** [20261225.6](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261225.6) 对应 [`7359fe09dba3`](https://github.com/xiaotangyuan528/inference-regression/commit/7359fe09dba33848266ac219648ded5a0cee3c87)。已从公开下载地址核对全部五份附件。其 SGLang 镜像在上述 Triton 编译阶段失败。

Linux 离线通过 525 项 Python、17 项 Node 测试。Script 回环覆盖 11 步，DSH 两次回环分别完成 7 次及 12 次决策。启动包模拟 32 种场景，含复用成品和新建镜像缺少 MoE 合并算子的情形。

### 2026-12-25　SGLang 纯文本加载与视觉编码器

A5 独立 Script 批次 `batch.yvjk_fhv`，运行 `c4db179a-5319-4c55-9646-acb7eb1c0366`，成品 `056056fd6858`。镜像原始入口已生效，单卡探测、Master、下载和安装通过。首次启动用时 212.308 秒，8 个进程均在构造 DeepSeek V4.1 视觉编码器时拒绝当前 MoE 通信后端。未开始业务写入。详见[故障现场与参数依据](a5-trials.md#纯文本模型加载)。

SGLang 适配器支持按运行配置声明 `language_model_only: true`。该轮 A5 试跑启用该选项并沿用当时的 DeepEP、Mooncake 和八卡并行参数。其他模型不自动继承该选项。Script 和 DSH 均按配置生成启动参数，首次启动和重启的归档都需包含该参数。没有修改引擎、权重、测试定义或正式站点。

**上版验证记录** [20261225.5](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261225.5) 对应 [`cec7ace1b795`](https://github.com/xiaotangyuan528/inference-regression/commit/cec7ace1b7951e87cc0a664b18f8aea1738b0427)。已从公开下载地址核对全部五份附件。

Linux 离线通过 522 项 Python、17 项 Node 测试及 Script、DSH 回环。用公开权重配置和镜像版本对应的 SGLang 源码离线核对架构名转换及视觉编码器的构造条件。模拟 A5 和 DeepEP 时，旧参数复现异常，新参数跳过视觉塔。后续完整 A5 加载与读写见首轮试跑记录。

### 2026-12-25　SGLang 成品复用镜像原始入口

A5 单卡对照确认，同一 TC-04 成品 `056056fd6858` 在框架覆盖入口时发生 `aclInit 507008`，保留入口后可读显存并导入算子。[日志位置与对照](a5-trials.md#成品镜像初始化)记录了镜像、返回值和验证边界。原失败在工作流启动前，无用例运行 ID。

[A5 环境](../environments/a5.yaml)在 `engines.sglang` 统一声明基础镜像和 `launch_env.UCM_ASCEND_INIT=image`。新增使用该引擎的用例自动继承，模型和连接器只维护自身参数及成品镜像别名。基础镜像检查、成品检查和八卡业务容器读取相同的入口策略。Script 和 DSH 都由 `matrix.py` 传递该配置，Docker 把 Bash 命令交给镜像入口。保留旧版默认和显式 `1` 的行为。独立试跑继续使用 Script，未改变站点指派或正式排期。单卡对照通过后，仍须用成品进行完整六步验证。

对于任一环境的 `engines.<引擎>`，允许声明 `base_image` 和 `launch_env`。显式模型配置可以指定其他基础镜像。启动变量按环境资源、引擎、模型配置、站点资源的顺序覆盖。预览通过 `launchEnvSource` 标出实际来源。每条计划独立持有镜像信息，部署摘要包含最终镜像和启动变量。回归使用临时测试目录增加一个全新模型，验证无需登记模型绑定即可继承。另验证 SGLang 的非法启动变量不会阻止 vLLM 用例组装。

**上版验证记录** [20261225.4](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261225.4) 对应 [`641bd7e3802c`](https://github.com/xiaotangyuan528/inference-regression/commit/641bd7e3802cb9bdeeec61f6784a6c80bb9709c9)。公开下载的五份附件均已核对摘要。Linux 离线通过 520 项 Python、17 项 Node 测试，Script 回环覆盖 11 步，DSH 两次回环分别完成 7 次和 12 次决策。启动包模拟 30 种情形，包含成品初始化失败时在启动模型前停止。

### 2026-12-25　A5 的 SGLang 运行环境检查

TC-04 的旧成品 `sha256:f06603e5ec8374920db1cea768fdd8499e229152ad781f2055857dec6763cd4b` 构建成功，独立 Script 运行 `81fb019e-168f-4b0d-8538-0fc0e9f85ec3` 在首次启动时退出。原始基础镜像 `774073ddd64d` 在没有引擎以外的业务组件时也能复现 `libsgl_kernel_npu.so` 未解析符号。此前的显存检查未覆盖算子导入。[镜像选择和实测边界](a5-trials.md#先验证-sglang-运行环境)记录了两轮不同的启动故障及动态库对照。

TC-04、TC-05 试跑环境改用官方 950 P250 `20261222` 的完整 ARM64 摘要。引擎适配器声明需要实际导入的模块，试跑入口在准备工具层之前检查基础镜像，在启动 Master 或用例之前检查成品。复用成品只检查成品。`--prepare-image` 保持无卡，`--probe-device` 仅用一张卡。保留原生动态库加载方式，不给用例注入全局符号开关。

完整试跑仍从 `manual_trial.py` 进入 `nightly.py`、Docker 和 Script，按下载、安装、启动、写入、重启、回读推进。仅试跑的镜像检查不调用 DSH 或推理服务。部署站点的定时器、指派、编排和出包仓保持原状。两组新镜像需分别取得 A5 业务证据后再讨论接入。

旧版[试跑包 20261225.3](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261225.3)来自 [`09e3b29b9cbe`](https://github.com/xiaotangyuan528/inference-regression/commit/09e3b29b9cbe5f56777106f552241afbe37a0a37)，已由 20261225.4 替代。[操作命令和依赖对照](a5-trials.md#先验证-sglang-运行环境)包括原始基础镜像、成品和六步试跑。Linux 离线回归通过 514 项 Python、17 项 Node 测试和 Script、DSH 回环。独立包模拟 28 种场景，另验证批量构建双组成功及两种单组下载失败。模拟的设备、引擎和连接器行为不计 A5 实机验收。

### 2026-12-25　A5 五组模型核对与 Mooncake 正式接入边界

[模型检查入口](../scripts/daily/inspect_models.py)从用例清单编译所有配置，只读取站点的环境与模型路径。检查主模型规格、量化描述、分词器、索引和 safetensors 文件头。TC-01 和 TC-04 分别核对引擎要求，复用同一目录的分片扫描。任何一组不完整都会继续检查其余组。该入口不分配设备，不触发 Workflow，也不将文件检查计为功能通过。

公开的 [GLM-5.3 W8A8](https://modelscope.cn/models/Eco-Tech/GLM-5.3-w8a8) 与 [W8A8C8](https://modelscope.cn/models/Eco-Tech/GLM-5.3-w8a8c8) 配置内容相同，主权重量化类型均为 `W8A8_DYNAMIC`，大小均约 712 GiB。后者另含 71 条注意力 KV 量化标记。TC-05 使用普通 ModelSlim W8A8，不能只看名字、文件总量或主类型。核对实际导出时只用注意力 KV 标记判断，单有 indexer 标记不代表 KV 量化。三份 GLM 真实元数据核对与 511 项 Python、17 项 Node、两组 DSH 本地回环均已完成，A5 实际文件完整性待现场检查。

[A5 预检包与试跑包 20261225.2](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261225.2)基于 `3829e022850f`，五个附件已从公开链接回读并逐字节核验。[A5 使用命令](a5-trials.md#在-a5-核对全部模型)通过隔离环境的初次执行和本地复检。使用真实的 GLM 模型配置、量化描述及索引，模拟分片与分词器，验证完整、截断、C8 权重和只读边界。新版本三组试跑做了 21 个离线场景。现场仍需确认模型下载和分片完整性。

**正式接入前的约束**　在隔离 Linux 环境中分别核对 [main 的站点预检](https://github.com/xiaotangyuan528/inference-regression/blob/edf359894954d0b9fe6ce63a8e3630361b66f88a/scripts/daily/tc02_site.py#L292-L296)和试跑分支 `7a96a7ae`。Script 和 DSH 两种模式都能预览 TC-02 → TC-01 → TC-03 的顺序，但只有前两组的组合通过 Nightly 制品范围检查。模拟 Wheel 已就绪，直接调用[选包逻辑](https://github.com/xiaotangyuan528/inference-regression/blob/edf359894954d0b9fe6ce63a8e3630361b66f88a/scripts/daily/candidate_inputs.py#L44-L61)仍将 Mooncake 标记为未完成。两个分支的相关回归分别通过 147 和 143 项。未连接 DSH 网关或执行三组真机推理。接入前需处理插件与 Store 版本匹配、临时 Master 启停和不同制品的失败隔离。

**Mooncake 正式合入后再定取包方式**　TC-03、TC-04 独立试跑先共用[固定版本](../config/trial-candidates.json)的插件 `0.1.0rc4`、KV Client `9ab97778` 和 Mooncake `80cfb69d`，各自使用匹配的推理镜像。暂不每日跟踪个人分支，不改 A5 正式看护。待相关改动合入 Mooncake 官方仓库，再根据官方是否提供配套的 Store、Master 和 KV Client 插件，选择下载成品或自行构建。届时还需复核版本匹配、重启回读及制品失败隔离。

**版本核对**　12 月 25 日核对时，[nrj868/Mooncake 的 develop](https://github.com/nrj868/Mooncake/commit/1aec32910b1510ac6a73a282c56a0e225018e47b) 已到 `1aec3291`。它与已跑通的 `80cfb69d` 插件接口头文件内容相同，源码树不同。[现有插件工作流](https://github.com/xiaotangyuan528/Mooncake/blob/137619f02753ebe9b55d6304746ac73fb791b887/.github/workflows/kvclient-plugin.yml#L34-L50)由标签触发，固定两份源码。[镜像构建脚本](../docker/mooncake/build-store.sh)单独构建 Store、Master 和传输引擎。[安装检查](../tasks/daily/plugin.py)要求镜像内 Store 的 Mooncake 提交与插件清单一致。旧包结果只归属已验证的版本组合。

**后续换源时复查**　[插件 Dockerfile](https://github.com/xiaotangyuan528/Mooncake/blob/137619f02753ebe9b55d6304746ac73fb791b887/.github/kvclient/Dockerfile#L7-L17)仅构建 `kvclient_mooncake_plugin` 再安装 `ucm` 组件。KV Client [`d1616001` 的安装清单](https://github.com/ModelEngine-Group/unified-cache-management/blob/d161600131afa84133c91e09e11655289198209a/kv_semantics/src/CMakeLists.txt#L174-L196)还需要 `kv_ns_size_tool`，插件目标不会生成它。用 CMake 3.31.6 和 Ninja 生成 Linux ARM64 构建图，以占位文件复核安装规则。旧版通过，新版仅有插件依赖时缺少该工具，补齐对应目标的输出后通过。两版按现有归档规则均只选取 4 个动态库和 `kv_metrics.yaml`，工具无需入包。此检查未实际编译新版 ARM64 库或执行 A5 推理。

### 2026-12-25　TC-03 首轮实机通过，TC-04 和 TC-05 的早期 P250 记录

- **TC-03**　A5 独立 Script 试跑 `a34a45f5-8676-4666-b070-c5a8ce14d097` 使用 vLLM-Ascend、GLM-5.3-Flash W8A8_MXFP8、Mooncake 插件 rc4 和 KV Client FAKE。写入 4/4、重启回读 5/5，验证到本轮文件和外部命中。成品镜像为 `sha256:8ff03a60b2dd8fc2b9c9aaef7420989be504313ff563d626a02df830537c2991`。详见[首轮凭据](a5-trials.md#tc-03-的-a5-首轮凭据)。这组待复跑，未修改现有定时服务。
- **TC-04 和 TC-05**　A5 曾载入 SGLang `cann9.3.0.P250-950-20261222.post1`，0 号卡返回 `HBM_OK`。后续发现该版本无法加载算子，以下内容仅作历史记录。[试跑包 20261225.1](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261225.1)按源码 `ae182745f345` 和完整镜像 ID 复用该基础环境。两组的成品分开构建，TC-04 还需与插件匹配的 Store。[批量准备脚本](../deploy/daily/prepare-trial-images.sh)只触发镜像准备，单组失败不会拦住另一组。TC-04 复用 TC-01 权重，TC-05 需要完整版 GLM-5.3 的 W8A8 ModelSlim 权重。
- **验证边界**　全量离线 505 项 Python、17 项 Node、两组 DSH 本地回环通过。三组试跑的 21 个隔离场景通过。使用公开附件和模拟 Docker 验证双镜像构建及任一组下载失败。仅 TC-03 新增了实际推理证据。试跑用 `manual_trial.py → nightly.py → Docker → Script Workflow`，DSH 和正式每日指派保持不变。

### 2026-12-24　TC-03、TC-04 共用的 Mooncake 镜像依赖安装

A5 的 TC-04 独立试跑在构建 Mooncake Store 镜像时中止。APT 已下载 `librdmacm1`、`librdmacm-dev`，随后本地安装返回 100。此时尚未启动模型。构建层和成品层均改用 `dpkg --install` 处理已下载的完整依赖集，依赖解析和下载仍由 APT 完成。TC-05 使用 UCM，不构建 Mooncake。

在隔离的 Ubuntu 22.04 amd64、APT 2.4.6 环境中，用本地软件源和两个具有依赖关系的测试包复现相同错误。改动后两层均安装成功。[APT 修复版，仍使用旧版 SGLang](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261224.1)对应提交 [`643913189559`](https://github.com/xiaotangyuan528/inference-regression/commit/643913189559132db973e13735c5be0cd693518d)，已从公开地址重新下载并核对四个文件的 SHA-256。见[验证命令和证据要求](a5-trials.md)。本轮不修改已安装站点、定时器或出包仓。

### 2026-12-24　A5 三组独立试跑的运行时与证据修正

[版本 tc03-05-a5-20261224.2](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261224.2)来自 [`000fb4b5af1e`](https://github.com/xiaotangyuan528/inference-regression/commit/000fb4b5af1e9fe451029a8d42b4d5f1900076e7)。已核对公开链接下载的三份启动包和 SHA-256 清单。[A5 命令和各组参数](a5-trials.md#a5-后台验证)仅供独立联调。

- **现场定位**　TC-04 的 APT 问题已越过。Script 服务 `tc04-retry-1798135832.service` 的批次 `batch.xf4ip4xi`、运行 `fdc16643-a826-498b-b675-5f060db2695b` 已完成下载、安装和插件符号检查。`daily.ZmHX8r7b` 内的 `output/write-engine.log` 显示首次启动 36.232 秒后退出。驱动 25.6.0 的 0 号卡在旧 SGLang 镜像中单独初始化也报 `E39011`。TC-01 的 vLLM 镜像在同一卡能读取显存。两次对照均没有模型、Master 或 KV Client，无法据此区分包校验、解压和安装故障。
- **处理范围**　TC-04 与 TC-05 在 A5 试跑时共用 `cann9.3.0-950-20261216` 基础镜像，成品仍分开构建。已核对五版 SGLang 950 的安装层，选定版本的 `memfabric-hybrid 1.3.1` 安装的 HYBM 文件 SHA-256 与 TC-01 成功样本一致。SGLang 实际启动仍待核验。TC-03 保留 vLLM-Ascend。三组都能先用 `--probe-device` 独立检查首张卡。正常试跑也会探测，失败时在加载模型前停止。探测成功不计入业务断言。TC-05 的在线试跑单独核对 GitHub 时间，避免 A5 快约八小时导致取错日期。离线计划、长期排期与主机时间保持原样。
- **验收**　TC-03 核对保存与提交的层号、键数和顺序，TC-04 核对实际 Store 的逐键写入结果，TC-05 保存提交或等待异常并核对每个 rank 的逐层完成记录。实时判定和归档复查共用相同规则。试跑仍按 `pyz → manual_trial.py → nightly.py --case --shared → Docker → run-daily.sh → Workflow` 执行，Script 顺序运行，不访问 DSH 网关。见[独立试跑说明及版本核对](a5-trials.md)。
- **接入条件**　离线回归通过 504 项 Python、17 项 Node、两组 DSH 本地回环与 21 项启动包模拟场景。新版本尚未在 A5 运行。先依次实跑、复核读写证据并复用同一成品镜像复跑，再按站点指派逐组加入。尚未改动已部署站点、通用套件或出包仓。

现场 A5 使用 Script、共享八卡，关闭通知。双用例倒计时试跑 `batch.72t6pcwg` 已通过。两组都使用 `0.1.0.dev20261224002+develop.a5`，Wheel SHA-256 为 `5296e44e748ec782b1bbdfb19959bbaa9d2d5e08760bed69c7235c4d95923c66`。TC-02 运行 `9cc9e2af-6e75-4d46-832f-8f4c06c35142` 写入 4/4，回读 6/6。TC-01 运行 `c4eca248-438d-43d3-85c5-2acbba62669c` 写入 5/5，回读 6/6。此记录只覆盖两分钟倒计时的双用例联调。北京时间 03:00 的长期排期已进入等待，首轮执行结果仍需另行核对。

| 项目 | 汇报内容 |
|---|---|
| **目标** | 1. 每日使用最新源码对应的候选包验证 KV Client 核心功能，失败时可定位到版本、请求和步骤。<br>2. 在已有执行能力内，新增、停用或删除用例只改测试目录。不同环境复用同一套调度、执行、验收和归档机制。 |
| **进展** | A5 已跑通 TC-02 和 TC-01，按站点指派串行执行。通用套件仍默认只启用 TC-02。TC-03、TC-04、TC-05 通过独立 Script 入口进行验证，尚未加入该站点每日任务。 |
| **下一步计划** | **[P0 · 五组用例接入](#p0-五组用例接入每日看护)**　复用成品复跑 TC-03，在 A5 逐组验证 TC-04 和 TC-05。每组先验证读写，再固定成品镜像并复跑，最后更新站点指派。 |
| **待决策** | [A2 与 A5 能否共用一个 Wheel](#a2-与-a5-能否共用一个-wheel)。建议先验证同包兼容性与性能，再决定是否统一。 |

### 2026-12-23　待讨论：A5 成品镜像由仓库统一交付

**决策状态**　仅记录方案。暂缓建设镜像发布流程，未上传完整镜像，未更改默认用例、定时任务或 Nightly 出包流程。

| 事项 | 记录 |
| --- | --- |
| 现场问题 | [已发布试跑包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc01-a5-20261223.1)包含启动程序和框架。TC-01 首次部署仍需从 Quay 拉取约 9.29 GiB 的 ARM64 基础镜像，再在 A5 构建工具层。现场 Docker 直拉超时，已通过终端代理下载并导入。TC-01 随后完成工具层构建和实机推理。 |
| 建议目标 | 在具备 ARM64 构建能力的环境中预制推理引擎和固定工具层，按版本发布成品镜像与校验清单。A5 首次部署或换版时下载、校验并导入，后续按完整镜像 ID 复用，无需现场构建或访问 Quay。 |
| 更新边界 | 引擎、基础环境或工具版本变动时重建镜像。每日单独拉取并安装当天 A5 Nightly Wheel。模型权重由宿主机只读挂载，凭据和站点配置留在运行环境。 |
| 存放位置待定 | 比较 [GitHub Container Registry](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)、内网镜像库及 [Releases 分卷下载](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)。Releases 单个附件须小于 2 GiB。看护仓为公开仓库，需先确认上游组件再分发许可、可见范围、目标机访问方式和存储成本。 |
| 后续验收 | 新机器只依赖约定的分发入口即可导入固定镜像。核对版本、架构、分卷与整包摘要及镜像身份。第二次运行复用本地镜像，换版失败可回到原镜像。TC-01 在 A5 写入、重启、回读和答案校验通过后再评估 TC-02 升级。 |

### 2026-12-23　A5 新版引擎先单独验证 TC-01

[独立入口与证据要求](../testcases/kvclient/TC-01/README.md#a5-单机准备)适用于 DeepSeek-V4.1-Flash。[环境配置](../environments/profiles/a5/profile.deepseek-v41-dp8.yaml)固定 vLLM-Ascend `v0.34.0rc1-a5` 的 ARM64 镜像和基础镜像 ID，使用 TP1、DP8 和专家并行。首次启动与重启各自保存引擎参数和 FA、WA 命名空间。读取当日 A5 Nightly，只使用 FAKE，保留原有业务断言。

- **已核对**　候选包 `0.1.0.dev20261223001+develop.a5` 已公开下载，摘要和来源符合[构建记录](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51242292545)。脚本模式与 DSH 模式均做了离线计划核对。Linux 回归覆盖参数、设备、错误镜像拦截、两次启动的配置核对及 DSH 回环。独立试跑包用公开模型配置、模拟分片和 NPU 快照完成了预览和预检演练。使用实包演练到模拟 Docker 调用处主动中断，批次按预期记为 `incomplete`，不作为真机通过记录。
- **现场定位**　A5 的外层目录只有配置和模板，实际分片和分词器在 `deepseek-ai/DeepSeek-V4___1-Flash`。首次试跑误选外层。显式指向内层后已通过模型文件预检，随后 Docker 拉取基础镜像时等待 Quay 响应超时。终端默认网络能读取清单，直连 DNS 超时。最大镜像层因 `curl 56` 中断，续传完成后 SHA-256 校验通过。
- **小层下载**　A5 已复用前 5 层，第 6 层在 221 字节上限处报 `curl 63`。实测 Quay 跳转响应为 1,341 字节，最终层为 221 字节且摘要正确。小于 64 KiB 的层改用 64 KiB 传输上限，最终文件仍须满足清单大小和摘要。Linux 下 34 项相关测试通过，回环 HTTPS 验证了跳转、复用和断点续传，独立命令已导入三层样例。现场已复用原缓存完成下载，详见[试跑步骤](../testcases/kvclient/TC-01/README.md#独立试跑)。
- **实机导入成功**　A5 上 18 层均通过大小及 SHA-256 校验，Docker 返回 `sha256:271d905bf78e47dcc75affbb742b5b504d163709620ed52981b53e3972839e6e linux/arm64`。保留本机基础镜像，复跑直接按 ID 使用。`TRIAL_IMAGE` 指加装工具后的成品镜像，不能填这个基础镜像 ID。
- **显存预检未完成**　`20261223.1` 试跑包（框架 `0f04d2b`）选择 Script 和共享八卡。8 张卡均有在运行的任务，每卡只剩 7,274～10,221 MB，低于每卡 50,000 MB 的预检下限。此轮在构建工具层前停止，没有启动引擎、生成运行 ID 或判定业务结果。之后在资源充足时完成了两次独立试跑。
- **[独立试跑脚本源码](https://github.com/xiaotangyuan528/inference-regression/blob/fdc86f7eaea339689f250df948450501c973fa4d/scripts/daily/manual_trial.py)**　优先核对完整模型，外层不完整时再查两层子目录，不重复计算软链接。缺少基础镜像时默认由 Docker 拉取。分支源码支持在拉取失败后使用终端代理，也可直接指定 `--image-cache`。现场已下载的 `20261223.1` 启动包需先用[续传脚本](../scripts/daily/trial_image.py)导入镜像。下载使用同一份固定清单，校验各层、系统、架构和完整镜像 ID，导入后再构建试跑镜像。实机的下载缓存和 Docker 本地镜像库分开存放，构建完成后记录 `TRIAL_IMAGE`，复跑可通过 `--image` 指定该 ID。 对 `curl 56` 等中断按实际文件长度重试，服务拒绝续传时保留断点。只交付启动包和摘要，成品镜像统一交付仍待讨论。
- **验证范围**　Linux 离线回归通过 474 项 Python 测试、17 项 Node 测试和两组 DSH 回环。源站在中断位置附近和尾部均返回 HTTP 206。配置和三个公开小层已完成真实续传及校验。Linux 回环服务两次断流均触发 curl 56，恢复后文件与原始数据一致。隔离环境以 Docker 18.09.0 客户端连接 29.5.2 传统镜像存储服务，验证三层小型样例的导入、ID、打标签和复用。当前测试机缺少旧版服务端要求的设备 cgroup，未复现完整 18.09.0 服务。Docker 29 的 containerd 镜像存储可能使用另一种 ID，额外演练中按固定 ID 校验被拦截。A5 现场使用 18.09.0 和 overlay2，已确认导入后的完整镜像 ID 与固定值一致。
- **后续实测**　2026-12-24，TC-01 两次单独试跑均通过，写入 5/5、回读 6/6，随后同一成品镜像通过双用例倒计时验证。详见[独立试跑记录](https://github.com/xiaotangyuan528/inference-regression/blob/16af2c561b55b3b6776e8dba90f57f89fd852b4f/docs/tc01-a5-trial.md)。共享试跑不参与 RC 放行。
- **保持现状**　生产站点、原定时器与默认清单均保持原样。TC-02 沿用 v0.30.0、TP8 和已有兼容补丁。TC-01 独立目录、镜像和报告均不覆盖 TC-02。

### 2026-12-23　按发布记录读取当日 Nightly

[出包与看护审查](nightly-wheel.md)覆盖官方源码、独立 Workflow、发布附件和安装后的文件。个人 Fork 的 Actions 已恢复。[A2 构建](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51230180636)与[A5 构建](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51242292545)均取自官方 `eb325cc53909`，按环境独立编号。A5 保留 UCM 的 PIN，仅关闭 KV Client 运行库的 PIN。官方源码和缓存槽位数未修改。

A5 取包按北京时间查公开预发布，校验本轮工作流、目标和摘要，实测三份公开附件与构建原件一致。已复核 17 个原生库和导入入口。安装器和升级器均能选择 Nightly，脚本和 DSH 分别进行本地回环验证。真机手动联调、真实定时触发、DSH 网关和通知送达均需独立留证。

[联调工具包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261223.1)已发布，八份附件的 SHA-256 均与本地原件一致。公开版安装器匿名下载 `0.1.0.dev20261223001+develop.a5` 并通过静态验包，三个旧版站点在隔离环境完成模拟升级，详见[操作与验收说明](tc02-a5-nightly.md#在-a5-上执行)。

### 2026-12-22　Wheel 后端范围与启用条件

当前用官方 UCM `develop` 的候选 Wheel 验证 KV Client＋FAKE，蓝区每日清单仍只启用 TC-02。`feature_26A_kvclient` 的 HCCP 动态加载能力还在测试。等该能力合入官方 `develop` 后，再从合入后的提交构建同一份支持 FAKE 和真实 ASU 的 Wheel。

届时蓝区在无盘框算子的环境中验证 FAKE。绿区下载同一 SHA-256 的 Wheel，另行加载黄区配套算子，验证真实盘框读写。两种后端分别验收。详见[分阶段出包、取包与验收方案](kvclient-wheel-backends.md)，其中列出了重新启动改造的条件、改动范围和回退步骤。

### 2026-12-22　按站点组装用例

本轮合入 [`codex/harness-composition` 的七个提交](https://github.com/xiaotangyuan528/inference-regression/compare/4a0168886a1194a270bc6780b2cdc2cd95ff38e9...e3207c71c9786f936ee14cfa53edd7847324e0bf)，保留主线的后端范围。既有 RC 选包和指定版本复验保持可用。后续 Nightly 接口见上方记录。合入代码不会更新已安装站点、启用定时器或放行 RC。

**制品与通知（2026-12-22）**　[打包工具](../scripts/daily/package_tc02.py)按用例携带所需可信摘要。只跑 TC-02 时不依赖插件清单。首次部署由[通知渠道](../scripts/daily/notification_channels.py)决定凭据输入，本地归档不能替代送达回执。[框架部署工具](../config/deployment.json)统一安装、手动运行和升级的下载版本，详见[部署入口核对](nightly.md#指派制品与通知)。本阶段保留既有候选包选择和校验方式，Fork 出包、补构建与发布流程另行维护。原有 A5 实测仍是旧版结果。

**重复动作与题库（2026-12-22）**　[场景](../tasks/daily/scenarios.py)为重复步骤分配独立 ID、引擎日志和交接材料。题库按题隔离请求和判定，宿主机复核原始回答及写入来源。Linux 离线验证中，临时 TC-06 通过 Script 顺序执行和 DSH 本地网关回环，覆盖两次重启回读及独立校验。TC-02 仍为默认单题、单次重启。见[接入示例](../testcases/README.md#重复步骤和多题用例)和[反例测试](../tests/test_composed_actions.py)。本轮未在 NPU 上运行。

**用例组装与站点指派（2026-12-22）**　[指派表](../config/examples/assignments.yaml) 决定站点运行哪些用例及采用 Script 或 DSH。未配置的站点沿用原清单。套件提供用例规格，环境按权重与并行度提供镜像和启动参数，[组装器](../scripts/daily/assembly.py) 为每批每组创建独立执行实例。用例声明写入、外部命中等业务要求，Connector 适配器提供原始指标和必需证据。用例摘要与部署摘要分别记录，临时选择不影响定时指派和 RC 范围。详见[站点配置](../testcases/README.md#一份清单指派到不同站点)。

**共享显存验收修复（2026-12-22）**　每个用例按同一批设备快照计算启动预算和预留量。站点验收从 `execution.json` 校验过的 `sharedHbm` 复算本轮参数，再核对计划摘要、运行参数、业务证据及资源释放。共享运行的功能结果可单独核对，仍禁止正式验收和 RC 放行。未记录预算的历史共享归档不补写证据。见 [显存回归](../tests/test_resource_plan.py)。

### 2026-12-22　候选包、系统服务与扩展用例

- **实机进展**。A5 日志中 `kvclient-daily.service` 已正常退出，`TC-02=0`、`DAILY_STATUS=passed`、`NOTIFICATION=disabled`。该片段缺少包清单、批次号和触发来源，不能归入某一新版本或计作凌晨自动触发。
- **出包边界**。个人 Fork 的 [KV Client 构建入口](https://github.com/xiaotangyuan528/unified-cache-management/commit/ff5988e3926da9a19cf25f8ce3437bd8525e273e) 使用干净的 `kv_semantics` CMake 默认值。Fork 主任务返回 Actions 禁用时，由[补构建工作流](../.github/workflows/kvclient-wheel-recovery.yml)核对标签和源码提交后出包。[rc16 构建记录](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50956003950)与[下载页](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc16)对应上游 `7c9da9bf`。上游再次合入后，日常任务要求匹配新提交的包，显式复验仍按指定版本执行。
- **部署和验收**。新装、升级、单次运行共用[可信清单目录](../config/wheel-replays.json)与[已验证基线](../config/trial-candidates.json)。[操作说明](tc02-download.md#站点验收与恢复)给出单次复验、故障演练、服务日志与定时证据核对。共享卡、固定包和关闭证书检查的批次均不用于正式放行。
- **扩展验证**。[临时分组](../testcases/kvclient/groups.yaml)与[每日清单](../testcases/kvclient/suite.yaml)分开。已核对 rc16 对应的 vLLM 整块回调、SGLang Direct Linker 批量写和逐层读接口。镜像、权重和回读证据仍需实机验收。
- **改造前基线**。Linux 上执行 `bash scripts/check-daily-offline.sh --dsh`，384 项 Python、17 项 Node 测试通过，含[服务日志与调用身份核对](../tests/test_nightly.py)。DSH 本地回环按 TC-02 和扩展示例分别执行 7 次和 10 次决策。未访问现场模型网关。操作指南和服务验证区分脚本与 DSH 证据。

### 部署包交付与复验

[解耦版部署包 20261222.2](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261222.2) 固定框架提交 [31dc5e7](https://github.com/xiaotangyuan528/inference-regression/commit/31dc5e7973c2f760bd5e02599010b14af836bc58)。本次仅交付看护框架及其部署工具，Fork 出包流程由另一项工作维护。候选包源配置、选包和补构建入口、GitHub 工作流均与基线 `4a01688` 相同。每日仍只启用 TC-02，未启动定时器、发送通知或放行 RC。

| 验证项 | 结果与边界 |
|---|---|
| 下载与一致性 | 两次从干净提交生成的 8 个文件逐字节一致。发布后匿名下载核对了全部附件。空目录执行 `install.py --download-only`、本地归档校验和升级器 `--verify-only` 均通过。安装、手动和升级入口使用同一份框架提交 |
| 站点演练 | A2、A5 各验证新装、独立手动、旧版升级 3 条路径。手动入口默认使用已有 rc13，显式复验可使用 rc16。未固定版本的站点仍按上游提交选包。演练使用本地已有 Wheel 和模拟设备，故意在 Docker 调用边界停止，不能计为 NPU 推理通过 |
| 现场待验 | 在目标机上核对启动、真实写入、重启回读和本轮报告。A5 共享预算按现场设备快照计算，历史实机成果见下文。真实定时触发、DSH 网关和通知收件各自验收 |

[SHA256SUMS](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261222.2/SHA256SUMS) 文件本身的 SHA-256 为 `760ff0ecccae6f1c6681b2a98669e0d1f91c270b13a7c234516294c68cad1d48`。具体命令见[操作说明](tc02-download.md)。

#### 历史部署包 20261222.1

[部署包 20261222.1](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261222.1) 对应框架 [10c654b](https://github.com/xiaotangyuan528/inference-regression/commit/10c654ba010931f49367d4d2a3ed650e210425ce)。它与候选 Wheel 各自版本化。安装器、手动脚本和升级器引用同一份框架代码。已从发布页匿名下载，8 个文件的摘要均一致，独立安装器 `--download-only` 拉取的归档和更新包内 Git bundle 也已核对。

| 核对项 | 结果和边界 |
|---|---|
| 首次安装与手动入口 | A2、A5 配置均能选择 rc16 的真实清单和 Wheel，运行到 Docker 调用。验证使用隔离 Linux 和模拟系统服务、机器、设备与容器边界 |
| 旧版升级 | 从 20261221.3 先只更新框架，模型路径、镜像、站点配置、原服务单元均保留。单次选 rc16 不改站点的 rc13。显式固定 rc16 后版本和摘要一起更新 |
| 失败恢复 | 在隔离环境中调用 `daily.py drill`，预期失败后同配置服务成功，报告给出 `localRecovery=confirmed`。用例结果和系统日志使用测试数据。手动来源时 `timerJournal=false`，仅匹配触发字段和同批日志时为真。换成别的批次日志，报告拒绝确认服务成功 |
| 现场剩余验证 | A5 对 rc16 做功能复验。另记真实定时服务的批次号、来源、使用的候选和演练后恢复结果。核对是否收件前不要把关闭通知算作送达 |

现场操作见 [A5 复验入口](tc02-a5-trial.md#已安装站点一次复验) 和 [站点验收与恢复](tc02-download.md#站点验收与恢复)。本阶段不自动开定时器、不通知、不发布正式版本。

### 2026-12-21 晚间　A5 使用 rc13 通过，日常出包切换到独立 KV Client 构建

- **实机证据**。脚本运行 `c1bcca7f-82b0-4987-97f8-5b4ec9a0f878` 对应 `daily.KLMJL9Qr` 的 `output/wheel-result.json` 和两阶段 `test-report.json`。本轮使用官方源码 `9ab97778` 构建的 rc13，退出码 0，未发通知。详见[晚间问题清单与验证证据](tc02-a5-trial.md)。不据此推断定时服务、DSH、真实盘框或 rc14 已通过。
- **生产候选包**。个人 Fork 出包分支 [codex/kvclient-pinned](https://github.com/xiaotangyuan528/unified-cache-management/commit/217140f59c614c0e4d56ee4474f0cda44fb6e5ae) 从同一提交构建 UCM 和独立 KV Client 产物，只有后者显式关闭注册优化。rc14 补构建通过，`delivery.py --verify` 从源码 `d157c5d6` 定位并校验已发布的候选。标签未出现主运行的原因仍需跟踪。
- **安装与手动复验**。[安装器](tc02-download.md) 支持 `--environment a5 --pin-tested-wheel --run`，站点按固定清单复验，实际运行重新获取共享显存快照。普通每日站点默认仍按上游提交选包。安装不主动开启定时器。已有站点保留原策略。
- **无卡验证**。隔离 Linux 中 `bash scripts/check-daily-offline.sh --dsh` 完成 365 项 Python、17 项 Node 测试及两组 DSH 本地回环，回环各含 7 次和 10 次决策。实际 rc13 文件和模拟设备用于检查 A5、A2 的离线安装、预检、系统服务调用和失败退出至 Docker 边界。使用 `--check` 只确认运行条件。

### 2026-12-21　A5 诊断版功能回归

框架 `db186db` 使用诊断版 `0.0.0rc121` 在 A5 950PR 八卡共享环境按 script 执行 TC-02。运行 `91dd0b38-260d-4bd6-8d8e-306770fae5b4` 完成取包、安装、启动、写入、重启、回读，`DAILY_STATUS=passed`，退出 0。见[诊断版与标准候选对照](tc02-a5-trial.md)。未启用通知。独立诊断包的结果不计作原版 RC、正式定时或 DSH 验收。已在随后的 rc13 复验中使用相同模型、镜像和断言。

### 2026-12-21　A5 写入与回读证据

A5 共享八卡脚本试跑 `3f6bf20e-f39e-4bd2-b28a-0b6a887d89d6` 使用 [KV Client 分支修复](https://github.com/xiaotangyuan528/unified-cache-management/commit/c40cdcfcc528cf5b9d751676171c3e21102a5b9e) 和临时版 `0.0.0rc121`，首次启动、写入 4 项检查及重启成功。回读 HTTP 200，文件访问事件溢出，整轮未完成。已在 Linux 复现并改为每个写入对象只观测首次读取。详见 [A5 对照记录](tc02-a5-trial.md)。后续 rc13 已按原始源码独立构建并复验。

### 2026-12-21　A5 主机内存注册

A5 脚本试跑 `9a581b79-c1b3-4712-b512-06cd3a6a04bf` 确认 `e529dc2` 的字符串命名空间和逐层配置均生效。该轮故障为 KV Client 注册 532480 字节主机内存时 CANN 返回 107000。rc10 与 rc11 都调用 HostRegisterV2 和 HostGetDevicePointer。新增同镜像独立探针，区分内存申请、注册、获取指针及释放。此时尚未验证缓存读写。

### 2026-12-21　A5 存储初始化

A5 脚本试跑 `6e8c1aca-edb8-42b5-83d0-12cbb337ecb3` 已加载 54 个分片，报告可用 KV 缓存 76.39 GiB。UCM 的 AsuStore 拒绝列表类型的命名空间，调用在首次推理前停止。已更新 FAKE 模板及启动前校验，独立验包与每日任务使用同一模板。见[复测记录及源码](tc02-a5-trial.md)。11 项相关离线检查通过，下一轮现场已越过命名空间检查。

### 2026-12-21　共享回归、验收与故障隔离

- 在脚本和 DSH 共用的 Docker 宿主机入口，启动前按卡复查设备型号、空闲 HBM 与进程。退出后确认本轮容器已删除，并核对进程集合。共享模式允许原有进程结束或增加显存，不处理其他进程。出现新的未知 PID 时不能证明资源已释放。下一条用例仍须独立通过启动前检查。
- `daily.py report --verify` 依据归档的计划、实际启动参数、业务断言、候选包和资源快照逐条复核。共享批次可保留功能通过证据，正式验收与 RC 均要求独占。脚本试跑不计作 DSH 验收。未找到会话、只有计划没有运行记录时不计通过。
- 已完成 157 项 Linux 离线回归。覆盖已归档报告重验、进程冲突、缺少设备证据、插件下载或启动异常与故障用例隔离。模拟场景只说明控制逻辑，实际卡占用与恢复需在目标宿主机复核。

### 2026-12-21　候选包补发与 A5 复测

- 蓝区 UCM Fork 中的 Wheel 标签已有提交，但未查到对应的推送构建。已通过[只读 ARM64 构建](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50718556360)补齐 [Wheel rc11](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc11)。实测匿名下载并校验该 Wheel 和 [Mooncake 插件 rc4](https://github.com/xiaotangyuan528/Mooncake/releases/tag/kvclient-mooncake-0.1.0rc4)，两者均对应官方 KV Client 提交 `9ab97778d52d349bc8d257a4ab346fe7ebd91959`。这两份候选配套供不同 Connector 使用，未放行周版。
- 新增蓝区补构建流程。只有获授权的出包入口才能在标签缺少触发记录时调用。先核对标签、源码和工作流，再校验构建产物，上传完整后发布测试预发行版。已运行、已失败或已取消的原任务均不由补构建替代。绿区继续只读下载。生产者异常按仓库隔离。
- A5 手动脚本批次 `71382605-5b8a-42e6-9cb5-e872ead86739` 在关闭专家并行后切换到了 Triton 路径，BF16 输入触发了 SwiGLU 编译异常。已在 A5 派生镜像中加入[上游单行修复](https://github.com/vllm-project/vllm-ascend/commit/06aac4532fc338f4db85c4cc71a0d84074de5f15)的构建步骤，核对原版与修复版摘要，并用两批现场日志分别复现两种故障分类。27 项离线回归通过。A5 运行仍需验证，详见[现场记录](tc02-a5-trial.md)。
- A5 手动脚本批次 `feea54f9-5195-4bcc-9e2b-4e8be8835867` 下载并安装了 rc10，首次启动用时 182.513 秒。关闭融合后，W8A8 路径在 `aclnnDequantSwigluQuantV2` 收到零值 `clamp_limit`，触发 `EZ0026`。本次配置只在 A5 W8A8 上关闭专家并行，保留 TP8、逐层与 FAKE 路径。待真机核对引擎启动和写入回读，不能从离线参数检查推断已恢复。

### 2026-12-21　A5 首次加载与共享策略

- **现场进展**　A5 的 `script` 手动批次 `d7bf8576-c7d8-4150-8b82-72969542c128` 已下载并安装 rc10。八个 Worker 的 W8A8 权重均加载完成，首次启动在 MoE 算子 `WeightNZ` 报 `EZ1013`，耗时 222.526 秒。未执行写入或回读。详见[日志定位及重跑步骤](tc02-a5-trial.md)。
- **分支变更**　手动入口和新装站点默认共享。旧站点保留原策略。A5 手动试跑按空闲最少的卡计算预算，默认预留 8 GiB，首启和重启沿用同一参数。只在该环境的 W8A8 配置里关闭 GMM 融合，并核对两个阶段的实际命令。共享批次用于功能回归，正式验收和 RC 继续要求独占。
- **验证边界**　已用现场卡表回放并核对[手动入口 3b10055](https://github.com/xiaotangyuan528/inference-regression/blob/3b10055a62fcf4426fdb0a4660913ff9f0250737/deploy/daily/manual-tc02.sh)的启动参数。[环境隔离回归](../tests/test_trial_budget.py)和 A3 离线预览均确认 A2、A3 不继承 A5 融合开关。实际引擎能否通过初始化、写入与重启回读仍须在 A5 验证。镜像构建时的本地 DSH 自检不能代替这轮结果。

### 2026-12-21　统一部署入口

本次打包用同一个 Git bundle 生成安装器、升级包和[手动试跑入口](tc02-download.md)。手动入口在新目录运行，不再单独向 GitHub 拉取框架源码。该入口使用脚本模式，默认 rc13，可指定收录的候选版本。安装时也可明确固定同一版本，未固定时按站点选包。显式复跑可附加清单摘要。新装默认共享，已有站点沿用原策略。离线核对了版本、摘要、错误清单拦截和入口参数，未接入 A2、A5 真机。

### 2026-12-21　前版 A2 联调与独立分支

- **上版记录**　 [tc02-a2-20261221.2](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261221.2) 和 [新装、升级、手动触发步骤](tc02-download.md)。在隔离 Linux 中复核了安装器、升级包、离线包及 rc10 清单与 Wheel 的摘要。用模拟设备、容器和服务验证到 Docker 调用边界，未启动真实模型。A2 尚无 W8A8 八卡验收结果。
- **独立分支**　基于 `e809d82`，已集中维护启动参数、权重版本选择和时间预算，按用例和制品源隔离故障。手动、定时运行共用站点配置，A2 选 `script`。隔离 Linux 的 331 项 Python、17 项 Node 测试通过。另用临时 Docker 运行 16 项 CPU 容器测试，无 NPU 推理。DSH CLI 使用本机模拟模型，TC-02 记录 7 个决策，测试副本 TC-06 记录 10 个决策。用 `bash scripts/check-daily-offline.sh --dsh` 复核，详见[分支记录](daily-decoupling-review.md)。

## 02 每日构建守护总体架构

一个站点每批使用一种编排策略，按指派顺序串行执行。每组独立准备容器、输入、日志和报告。多个站点可以读取同一份指派表，各自选择匹配本机的任务。调度服务在本机启动，无需跨机控制权。

```mermaid
flowchart TB
    A["本机定时或手动触发"] --> B["任务指派<br/>选择站点、用例与策略"]
    B --> P["组装本批执行实例"]
    C["用例规格<br/>场景、题库、通过条件"] --> P
    E["环境规格<br/>模型、固定镜像与设备"] --> P
    P --> F["预检与保存计划<br/>按需下载候选，复查资源"]
    subgraph D["每组独立的 Docker 容器"]
        direction TB
        H["Script 按序选择<br/>或 DSH 根据状态决策"]
        G["运行核心<br/>校验动作和依赖"]
        I["安装与引擎启停<br/>推理与缓存读写"]
        G -->|状态与日志| H
        H -->|下一步| G
        G -->|批准动作| I
        I -->|结果与证据| G
    end
    F -->|就绪组| D
    D -->|执行结束| J["宿主机复核与归档<br/>检查证据及资源释放"]
    F -->|缺项组记录原因| J
    J --> K["汇总批次与通知"]
    J --> L["独立核对 RC 条件"]
```

**指派与运行的边界**　[任务指派](../tasks/daily/assignment.py)选择本机的运行范围和策略。[组装器](../scripts/daily/assembly.py)把用例、环境和本次显存预算绑定到批次中的独立实例。`summary.json` 的 `instances` 可定位每组计划摘要、制品类型和设备。`cases` 记录实际运行 ID、报告位置、资源释放和业务结果。`execution.json` 保留通知和发布前的执行记录。

### 手工运行和批次查询

已安装的 A2 在框架目录执行 `python3 daily.py check` 检查站点，`python3 daily.py run` 启动与定时器相同的服务。安装、更新默认不启动推理。更新器显式选择 `--run` 时，服务在本批次只解析一次候选版本，每组启动容器前复查设备。单独执行的预检与下一次实际运行各自选择当时的最新候选。

| 操作 | 命令或约束 |
|---|---|
| 查看本轮计划 | `python3 daily.py plan --case TC-02 --version 0.1.0rc13`。部署前可通过 `--config` 指定配置，未配置时预览 A2 示例。 |
| 单次复跑 | `python3 daily.py run --case TC-02 --version 0.1.0rc13`。仅查询该版本的清单和包，沿用站点策略。独占站点需要临时共享时另加 `--shared`。 |
| 本地候选 | `python3 daily.py run --case TC-02 --local /data/candidates/rc10 --manifest-sha256 <可信清单摘要>`。清单与同名制品放在该目录，制品也可放在其 dist 子目录。摘要可从站点可信配置读取。仍会检查源码、版本、内容摘要和包结构。 |
| 查看进度 | `python3 daily.py status`、`python3 daily.py logs --case TC-02 -f`、`python3 daily.py report`。默认选择最近的实际运行，跟随时固定批次。可指定 `--batch batch.XXXXXXXX` 查看预检或历史记录。 |

单次指定用例、版本、本地目录或共享卡时使用独立的只读联调入口，沿用相同的站点、执行器与判据，不更新正式候选记录，不发布 RC，不计入定时和故障恢复验收。默认上游查询失败保留原始失败原因，不回退到旧包。

**P0 离线证据**　2026-12-18，Linux x86_64 隔离环境下 `bash scripts/check-daily-offline.sh` 通过 254 项 Python 与 17 项 Node 测试。覆盖指定版本独占复跑、下载后资源变化、离线包篡改和报告定位。Script 和 DSH 的编排路径已核对，设备与外部模型未实跑。

### 场景、适配器与部署清单

- [场景编译](../tasks/daily/scenarios.py)支持步骤列表或有明确前驱的单链。仅接收注册过的动作，不从 YAML 读取命令。首批五组仍用写入、重启、回读。单独写入和同引擎外部回读适用于诊断，均不能替代 RC 所需的重启证据。
- [引擎适配器](../tasks/daily/engine_adapters.py)提供镜像依赖、内存参数和启动命令。[Connector 适配器](../tasks/daily/connector_adapters.py)声明制品、安装器、传输模式及必需读写证据。通用任务管理健康检查、启停和数据交接。通用断言、适配器最低要求及用例自定义断言必须同时通过。
- 环境按[引擎与模型规格](../environments/bindings.yaml)选择[共享调优配置](../environments/profiles/a2/profile.minimax-w8a8-tp8.yaml)。站点负责实际卡号、独占策略及镜像 ID。已安装站点的手动和定时入口都由批次按用例检查配置，一组有误时其他就绪组继续运行，整批保留未完成状态。
- 首次部署多组使用 `python3 install.py --site /绝对路径/nightly.json --check`。预检读取 v2 清单与各组已准备的固定镜像，再去掉 `--check` 进行部署。单组原有安装命令保持兼容。

**P1 离线证据**　Linux x86_64 下 260 项 Python 和 17 项 Node 回归通过。临时套件验证了新增 TC-06、分组隔离、单次启动与双次启动的显存核对、缩短场景阻断放行、多用例安装前检查。首次回归发现独立探测包缺少适配器依赖，已补齐并复测。没有启用另外四组，尚未在 A2 运行新增诊断场景。

### 制品来源、通知和验收

| 能力 | 单一职责与验证边界 |
|---|---|
| [候选选择](../scripts/daily/candidate_inputs.py) | 默认从 GitHub 获取最新提交对应的候选。可配置只读 HTTPS 制品站，或显式指定版本、本地目录进行联调。每批固定一次来源和摘要。单个仓库缺包、清单错误或缺少独立摘要，只阻断受影响的组。 |
| [执行归档](../scripts/daily/execution_archive.py) | 用例结束后先写入并读回 `execution.json`，将执行摘要记录到 `summary.json`。业务结果、归档、RC 和通知分别记录。关键归档失败会阻止放行，保留已取得的用例结论。 |
| [通知适配](../scripts/daily/notification_channels.py) | 策略决定是否发送，渠道负责凭据和传输。A2 关闭通知。可先用 `outbox` 检查本地消息，只有真实渠道确认并核对收件才算送达。正式运行不因缺通知凭据跳过用例。 |
| [调度取证](../scripts/daily/scheduler_evidence.py) | 手动与定时共用正式服务。通过定时器触发信息、服务调用 ID 和日志内的本批报告路径核对定时来源。单次联调和手动启动都不能冒充定时触发。 |
| [发布规则](../scripts/daily/promotion.py) | 统一校验正式范围、模式、资源独占和可信来源。复核全部必需用例的决策、业务断言和实际包。缩短流程、共享卡、临时 TLS 例外、指定版本和只读制品站均不发布 RC。 |
| [部署目录](../scripts/daily/site_layout.py) | 首次部署绑定代码和配置目录，按同一份模板生成并检查服务单元。工作目录、归档盘与模型路径由站点维护，已有 .7 环境可原地更新。 |

**P2 离线证据**　2026-12-18，隔离 Linux x86_64 下 275 项 Python、17 项 Node 和 16 项 Docker CPU 回归通过。DSH 0.2.2-rc.1 使用本地模拟网关和任务，TC-02 运行 `ac6dbe33-58c1-47ad-a3b0-f830ce371d7c` 有 7 次决策，临时 TC-06 运行 `30df7682-7e34-4de7-a61c-8466a71fb748` 有 10 次。实际下载的 rc10 Wheel 与提交 `701d2b63bb624e520b3d1e24c2e08695233bf56a` 一致，离线交接与二次校验通过，修改副本后复核拒绝。未在 A2 上加载本轮模型或进行外部通知。

### 模块分工与修改范围

| 变更需求 | 维护入口 | 运行时如何使用 |
|---|---|---|
| 换测试根目录、选套件、设置公共等待时间 | [每日配置](../config/nightly.yaml) | 默认 `test_root: testcases`、`suites: [kvclient]`、`environment: a2`。相对路径从仓库根目录解析，另可指定绝对路径 |
| 新增、移除、调整执行顺序 | [套件清单](../testcases/kvclient/suite.yaml) | 按目录发现用例。`enabled_cases` 依次指定启用项。未启用的用例不会占用设备 |
| 调整场景、模型、并行度、数据和通过标准 | [TC-02 配置](../testcases/kvclient/TC-02/case.yaml)与[用例说明](../testcases/kvclient/TC-02/README.md) | 公共[场景](../testcases/common/scenarios/cache_restart_readback.yaml)定义步骤和必查项。单组配置补充模式证据，也可使用独立题库和附加断言 |
| 更换机器或映射本地镜像、权重 | [环境模板](../environments/a2.yaml)、[镜像表](../environments/images.yaml)、[站点示例](../examples/nightly.json) | 环境提供资源默认值，站点提供本机镜像完整 ID、模型绝对路径、已分配卡号等。凭据留在宿主机受控配置中 |
| 切换策略或变更某一站点的任务 | [指派表](../config/examples/assignments.yaml)、[指派规则](../tasks/daily/assignment.py) | 指定 `environment` 和可选的 `station`，只让目标站点执行所选组合。本站已有显式 `mode` 时须与指派一致 |
| 新增执行能力 | [批次入口](../scripts/daily/nightly.py)、[计划解析](../tasks/daily/plans.py)、[任务分发](../tasks/daily/dispatch.py) | 解析受支持的步骤并生成实际 Workflow。新增引擎、Connector 或全新动作时补相应适配器和测试 |
| 变更发布策略 | [放行规则](../config/release.yaml)、[复核程序](../scripts/daily/promotion.py) | 单独核对必选范围、同一候选、DSH 决策和业务报告。修改测试清单不会自动降低放行要求 |

### 配置如何合成

1. **调度和机器分开配置。** [定时器](../deploy/daily/kvclient-daily.timer)按宿主机本地时间每天 01:00 触发[同名服务](../deploy/daily/kvclient-daily.service)。服务读取 `/etc/ucm-daily/nightly.json` 覆盖仓库默认值。镜像别名依次从镜像表、环境、站点合并。权重路径依次取站点、环境的 `models[模型名]` 映射。无映射时在 `model_root` 下取用例的 `checkpoint.directory`，未指定时取模型名。正式预检要求本机镜像和权重均可用。
2. **业务配置逐层继承。** 套件提供场景、题库、后端和推理参数的默认值。单组可覆盖参数，通过 `minimum_deltas` 设指标下限或通过 `verify.py` 追加断言。场景和单组声明的内置检查项合并后须与适配器要求一致。设备数量由用例声明，宿主机只从分配给本任务的卡列表选择，按顺序取前 N 张并预检。
3. **运行前固定本轮输入。** 宿主机用 `batch.*/plans/<编号>/case.json` 保存解析后的步骤、问答和判据，记录 `planSha256`。可选的 `verify.py` 一起保存并校验摘要。容器只读挂载本组计划和候选，宿主机完成后按原计划核对。
4. **兼容旧站点。** 旧版含 `cases` 的站点仍保留原有用例选择和路径。切换到版本 2 时，先备份站点文件，迁移模型、镜像和资源映射，把执行范围写入套件，分别预览并核对差异。旧版站点不会自动改用新清单。

## 03 核心流程与正式用例接入

### 一轮如何运行

```mermaid
sequenceDiagram
    participant H as 宿主机
    participant C as 容器内运行核心
    participant D as DSH
    participant T as 任务与用例
    H->>H: 加批次锁，解析清单并保存计划
    H->>H: 逐组检查输入，缺项组记录配置位置并停止
    H->>H: 为就绪组固定上游提交，下载并校验候选
    loop 按清单逐组处理
        H->>C: 复查资源后启动固定镜像，挂载本组输入
        loop 逐步决策直到结束或阻断
            alt 本站使用 DSH
                C->>D: Workflow、状态、前序结果和日志
                D-->>C: 请求执行一个任务或结束
            else 本站使用 Script
                C->>C: 按 Workflow 顺序选取下一步
            end
            C->>C: 校验动作和前置条件
            opt 允许执行
                C->>T: 提交单个任务
                T-->>C: 退出码、业务报告和证据
            end
        end
        C-->>H: 本组结果、决策与运行 ID
        H->>H: 复核、清理和归档
    end
    H->>H: 汇总批次，核对发布条件并通知
```

1. **检查输入并选包。** [资源检查](../scripts/daily/preflight.py)按启用清单检查模型、镜像、卡、驱动、端口和报告盘，故障组记录所需配置文件和字段。[候选处理](../scripts/daily/delivery.py)按就绪组确定需要的制品。UCM 使用带 KV Client 的 Wheel，Mooncake 使用独立插件。每种候选在本批只下载一次，核对上游提交、清单与 SHA-256。绿区只读下载，缺少匹配包时记录未完成，保留其他可运行组。
2. **逐组执行。** [矩阵执行器](../scripts/daily/matrix.py)按本站最终策略调用 `scripts/run-a2-docker-daily.sh`，容器执行 [run-daily.sh](../scripts/run-daily.sh)。脚本按任务图顺序运行，选择 dsh 时由 [DSH 入口](../scripts/daily/run-dsh.mjs)驱动运行核心逐次请求动作。TC-02 的依赖顺序为 `download → install → start → write → restart → readback`。其中 `download` 从只读目录取包并再次校验。六步成功后还需完成结束决策。
3. **异常隔离。** 名称重复、清单为空或全局配置错误会阻断批次。单条用例配置错误、单仓缺包、单组启动失败只影响相关组。DSH 连接或决策异常记未完成，保留日志，禁止自动切换成脚本继续。
4. **复核。** 宿主机[核对证据](../scripts/daily/evidence.py)，包括 `case.json`、`workflow.json`、实际镜像 ID、包摘要、`decision-*.json`、步骤执行结果和业务报告。`batch.*/summary.json` 记录启用项、未启用项、缺少的发布必选组和每组报告位置。业务结果、通知回执和实际收件分别核对。

### TC-02 如何判断通过

TC-02 使用 MiniMax-M2.7 W8A8-QuaRot、8 卡 TP8 和专家并行，覆盖 vLLM-Ascend → UCM → KV Client → FAKE 的逐层读写。模型推理使用实际权重，FAKE 只承担存储后端。下面是正式用例要求，运行进展见第 04 节。

| 检查点 | 执行动作 | 必须取得的结果 |
|---|---|---|
| 版本与启动 | 校验候选，安装 Wheel，启动服务 | 包来源与摘要相符，选定镜像、模型、设备和缓存方式正确，服务可接收请求 |
| 首次写入 | 提交[固定材料和问题](../testcases/common/datasets/workshop.json)，记录请求前后指标 | 最终回答匹配参考答案之一，观察到 KV Client 写入、逐层保存及本轮产生的 FAKE 文件 |
| 重启回读 | 保留本轮 FAKE 数据，重启引擎，重放相同请求 | 再次独立判定回答，要求外部命中、KV Client 加载、逐层等待完成并实际读取本轮写入的对象 |
| 结论与归档 | 核对两阶段 `test-report.json`、`observations.json` 和 `io.json` | 无相关缓存错误，必查项全部通过。能从批次追溯到版本、运行 ID、动作和请求 |

[答案检查](../tasks/daily/case_probe.py)剔除思考段并规范化最终回答。当前题目问研讨会地点，`Shanghai` 和 `上海` 均可接受。两次回答可以不同，含有目标词的否定句不通过。回答正确仍须证明命中并读取外部数据。业务断言不通过记 `failed`，执行异常或必需证据缺失记 `incomplete`。

### 增删用例需要改哪里

1. **添加。** 在 `testcases/kvclient/` 下复制相近用例，新目录名与 `case.yaml` 的 `id` 一致。按需修改步骤、模型、资源需求和检查项，更新同目录 `README.md`。新目录先保留在清单之外。
2. **扩展。** 已支持的动作可在 `testcases/common/scenarios/` 组合。需要独立试题时使用 `data.json`。需要额外断言时提供经过评审的 `verify.py`，由独立任务接收各动作的 JSON 证据并输出布尔值。附加断言只能收紧条件。详见[接入步骤和示例](../testcases/README.md)。
3. **启停。** 在独立验证副本里启用新组。通过后加入套件的 `enabled_cases`。有独立指派时，修改本站的 `cases` 或站点 `enabled_cases`。停用只改对应清单，永久移除前核对所有站点和独立放行规则。使用新算力设备、全新动作或未适配的引擎时，需补充环境或执行能力。

在 Linux 仓库根目录执行以下离线预览。第一行使用仓库默认配置，第二行用于已部署的站点。预览只读取配置，不联网、不分配设备、不发通知。

```bash
python3 scripts/daily/nightly.py --plan
python3 scripts/daily/nightly.py /etc/ucm-daily/nightly.json --plan
```

核对 `enabledCases`、`cases`、`errors` 和 `missingReleaseCases`。默认只启用 TC-02。其余 4 组未启用，其中 TC-01、TC-05 属于 [UCM 放行必测组](../config/release.yaml)，因此默认计划的 `missingReleaseCases` 只列这两组。`--all` 预览不会更改每日清单。若计划符合预期，再按[部署步骤](nightly.md)在目标机器预检。

### 每日结论和 RC 放行

- **每日结果**覆盖本批全部启用组。当前 TC-02 通过只能证明本组通过。[RC 复核](../scripts/daily/promotion.py)按顺序返回首个不适用原因，依次检查共享卡、指定版本联调、只读来源、下载证书例外、编排模式和必测范围。前置检查通过时，A2 的 `script` 对应 `mode-policy`。只有前五项都符合且缺少必测组时才返回 `partial-scope`。
- **UCM RC** 要求 TC-01、TC-02、TC-05 使用同一份 Wheel 并通过复核。Mooncake 独立插件组失败会影响每日结论，UCM Wheel 的放行按自身三组证据判定。增删用例时保持放行规则独立，防止意外放宽条件。
- **发布操作**按现有策略在周五检查。绿区关闭自动出包和发布写入。后续启用前需在授权环境演练。部署包的 GitHub 预发布页仅用于传递框架和工具，与待测 Wheel 的 RC 判定相互独立。

## 04 阶段性验证与能力边界

### 2026-12-22　组装与验收回归

- A2、A3、A5 分别用 Script、DSH 离线预览 TC-02，得到同一份业务定义和三份部署摘要。共享显存按原始设备观测重算，仍禁止正式放行。独立手动脚本选择 TC-02，站点指派和套件清单保持不变。
- [报告校验](../scripts/daily/report_checks.py)由单组收尾、批次验收和 RC 复核共用。两次重启回读的第二份证据能独立归档。缺题、缺步骤、替换写入对象或删除新版报告的步骤标识均无法通过。旧单题摘要仍可按原协议读取。
- Linux x86_64 使用 Python 3.12.16、Node.js 24.24.0，416 项 Python、17 项 Node 和 16 项真实 Docker CPU 回归通过，覆盖超时、互斥和恢复。DSH 使用本地模拟网关，TC-02 有 7 次决策，临时扩展组 TC-06 有 12 次决策。安装、升级及手动入口演练使用替身检查到 Docker 启动边界。各项均未加载模型，也未触发正式发布或外部通知。

| 离线编排证据 | 运行 ID | 验证范围 |
|---|---|---|
| TC-02 · DSH | `1fd34ebc-dd56-4155-b0eb-40ec7f37be3d` | 候选下载至回读的六个动作及结束决策 |
| 临时 TC-06 · Script | `f9cef59b-ae53-44a2-a0d9-d41d801ca012` | 无模型网关，11 个动作顺序执行 |
| 临时 TC-06 · DSH | `c9219ffc-4e57-4ce5-a290-b19ba42866e4` | 两次重启与回读、附加验收、结束决策 |

复现入口见[五项复核](daily-decoupling-review.md#本轮五项复核)。临时用例由测试脚本在临时目录生成，未加入每日清单。

### A5 手动联调 · 2026-12-21

[TC-02 现场问题与缺陷记录](tc02-a5-trial.md)列出现场现象、处理、回归与剩余风险。使用 [A5 资源配置](../environments/a5.yaml) 和同一份 TC-02，保留 W8A8、TP8、逐层写入和重启回读判据。现场完成安装和模型权重加载，遇到融合算子配置错误。当前为脚本联调，尚无完整的 A5 业务通过结论。

| 问题 | 结论 |
|---|---|
| 950PR 八卡全部报健康或 HBM 信息缺失 | 确认是设备表解析缺陷。已支持分列型号和无 Chip 的进程行，现场复测可读取每卡剩余 HBM |
| 第二次预检要求 111,412 MB，最低剩余 76,658 MB | 原 85% 预算触发保护。现场改用固定 50% 后八卡均加载完权重。新入口按当时的卡表回放计算为每卡 66 GiB，另预留 8 GiB |
| `WeightNZ` 动态配置缺失 | 脚本批次 `d7bf8576` 首启报 `EZ1013`，尚未执行缓存写入。仅 A5 对应的资源配置关闭融合。A3 编译清单包含该算子，仍须用匹配镜像实跑 |
| 证书、静默下载和共享入口 | 单独记录信任链与操作问题。临时例外和共享模式不改变正式站点策略 |

### TC-02 切换 W8A8 主模型 · 2026-12-21

[8 卡部署包 tc02-a2-20261221.2](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261221.2)使用[框架提交 b889395](https://github.com/xiaotangyuan528/inference-regression/commit/b88939560dd67ac82763171cf78d7171daf58d1a)。现有站点使用 `update-tc02.pyz`，新装使用 `install.py`。附件摘要见 [SHA256SUMS](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261221.2/SHA256SUMS)。

- [用例配置](../testcases/kvclient/TC-02/case.yaml)保留服务名 MiniMax-M2.7，权重默认目录为 `/data/models/MiniMax-M2.7-w8a8-QuaRot`。可用站点 `models["MiniMax-M2.7"]` 指定实际位置。原 FP8 预检只能作为历史证据。
- [升级入口](tc02-download.md)先核对 W8A8 量化描述、模型层数、分词器和权重分片。启动与重启均使用 TP8、专家并行和 `--quantization ascend`。不启用 EAGLE、四卡或自动降卡。写入、重启回读和参考答案判据保持不变。
- 定时器和手动正式入口共用站点配置。单次指定版本只用于联调。A2 仍采用 script 和固定 Docker 镜像，DSH 使用同一份任务计划并逐步决策。实机加载、逐层写入和回读结果待 A2 验证。
- 在隔离 Linux 环境运行 `bash scripts/check-daily-offline.sh --dsh`，291 项 Python 测试和 17 项 Node 测试通过。[新增回归](../tests/test_minimax_w8a8.py)覆盖选卡数量、错误权重拦截、升级预览和两次启动参数。真实 DSH 配合本地模拟网关和任务完成 TC-02 的 7 次决策与扩展用例的 10 次决策。

隔离 Linux 演练覆盖全新安装、从 20261218.7 和 20261221.1 升级、重复升级，以及安装器和站点目录两处复检。错误目录或旧 FP8 权重在切换前被拦截。手动指定 Wheel 0.1.0rc10 的脚本入口核对到 Docker 启动参数。演练采用真实候选包、发布的量化描述和分片索引，模拟权重内容、服务管理和设备，不计入 A2 业务验收。

### TC-02 启动失败与恢复 · 2026-12-18

| 位置 | 观测与处理 | 结论 |
|---|---|---|
| A2 实机，Docker，script | 运行 `bc531637-d52f-4e67-aa59-044f9b1ff24a` 使用 rc7。下载和安装成功，FP8 权重加载耗时约 25 分钟。显存比例 0.80 时，`output/write-engine.log` 报告 KV 缓存剩余 −1.48 GiB，随后无法分配缓存块 | 停在首次启动，未执行写入或回读，已手动停止 |
| 用例配置 | [TC-02 A2 参数](../environments/profiles/a2/profile.minimax-w8a8-tp8.yaml)为两次启动指定显存比例 0.85，每卡要求至少 58,000 MB 空闲。站点显式设置比例时优先，空闲下限取更严格的值。验收检查两次实际参数 | 分支新装默认共享 8 卡，正式验收须显式切换独占。实际 KV 容量仍需在 A2 复测 |
| Linux 隔离 Docker，script | [启动状态检查](../tasks/daily/engine_health.py)在模型服务父进程存活时识别模拟的 −1.48 GiB 和分配失败。运行 `ef26a4b2-5dd9-4fcd-aa76-b2944dced14f` 的启动步骤约 4 秒返回未完成，后续步骤跳过。保留旧锁文件复跑 `1c52c98d-13b5-4be5-a594-5088ebb579ba`，6 个步骤通过 | 验证失败处理、隔离和下一轮恢复。NPU、模型、候选包及缓存读写为模拟数据 |
| 正式入口 | 手动和定时均进入同一服务，按站点 `mode` 走 Docker。脚本按任务顺序执行，不访问模型网关。手动运行可观察当前步骤、耗时及分片进度 | 下载、安装、启动、写入、重启、回读。定时触发和 A2 缓存断言待现场验证 |

[控制器锁](../scripts/run-daily.sh)按本轮报告目录隔离。宿主机卡锁及容器内卡组锁使用 `flock`，描述符关闭后自动释放。[锁回归测试](../tests/test_daily_host.py)保留历史锁文件并确认真实持锁时重复启动被拒。异常清理只处理本轮标签匹配的容器，随后检查容器及卡的释放情况。站点日志和失败证据保留，不手动删除锁。

### A2 安装、手动触发与离线证据 · 2026-12-21

[上一版预发布](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261221.1)对应[框架提交 394c645](https://github.com/xiaotangyuan528/inference-regression/commit/394c6457458236bd5652c2976ac1de97b468cd2e)。[操作指南](tc02-download.md)分别给出新装、更新与复跑命令。新装和更新均不自动启用定时器。

| 检查 | 结果与边界 |
|---|---|
| 安装与升级 | 在临时 Linux 环境执行真实部署包和 .7 到本版的 Git 更新，验证重复更新、拒绝覆盖本地修改、保留模型和镜像。新装批次 `batch.jx_w8gw1` 完成预检，未启动推理。模拟 ARM64 主机、设备、镜像及系统服务。 |
| 手动与多组试跑 | 实际读取 rc10 和插件 rc3 的清单及文件。默认手动批次 `batch.bqo2omdl` 经模拟服务调起 TC-02，在 Docker 启动命令处注入失败，按预期返回 incomplete。另四组分别验证到同一边界。只有 TC-02 配好资源时，其余四组独立报告缺项。补齐模拟资源后五组预检通过，定时清单仍只有 TC-02。 |
| 离线回归 | Python 3.12 下 285 项、Node.js 24 下 17 项及实际 Docker CPU 测试 16 项通过。DSH 通过本地模拟网关对 TC-02 作出 7 次决策（`e85074b2-dd2c-4fb5-923b-5bdc48d7dd5e`），对扩展组作出 10 次决策（`d13da262-6a07-48c2-9136-ce2a84d20fd0`）。本轮没有调用 A2、外部模型网关或真实通知服务。 |
| A2 现场顺序 | 先用 `python3 daily.py run` 验证默认服务，核对两次引擎启动、答案、逐层读写、外部命中、加载证据、报告和清理。再检查定时触发与通知。其余组单独验证通过后，逐条加入 `enabled_cases`。 |

### 单组运行与五组预检 · 2026-12-21

- `install.py` 完成首次部署及预检。站点 `mode` 决定脚本或 DSH 编排。正常手动入口 `python3 daily.py run` 和定时器调用同一 systemd 服务，经 nightly、用例清单、固定 Docker 和任务定义执行。A2 按 script 顺序运行，关闭通知。DSH 的决策验证单独保留。
- [用例接入](../testcases/README.md)分为离线预览、主机预检、单组试跑和启用四步。`plan --all` 与 `check --all` 读取完整目录，另报真实计划 `scheduledCases`。本地 Master 可按需从 TC-03 或 TC-04 取镜像与端口，沿用预检的配置，不改变已启用清单。
- [接入回归](../tests/test_case_rollout.py)只修改外部用例目录的 `enabled_cases`，按顺序从 1 组扩展至 5 组。模拟 TC-04 依赖缺失时其余 4 组仍能预检。接入前需准备模型与对应固定镜像，Mooncake 两组还需匹配的 Store 和可达的 Master。上述结果只覆盖框架接入，五组在 A2 上的完整验收仍需现场证据。

### 同源候选核对 · 2026-12-21

两仓均对应 [UCM develop b186cf5](https://github.com/ModelEngine-Group/unified-cache-management/commit/b186cf59affa2c137d5c932995b20eced439627b)。已分别下载、校验清单和包，并运行 `delivery.py --both --verify`，两仓返回 ready。

- [UCM Wheel 0.1.0rc10](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc10) 的 Fork 标签未触发构建，本次用[独立 ARM64 构建](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50712844954)补齐。下次代码变化仍需核实自动出包，缺包时不可沿用旧包。
- [Mooncake 插件 0.1.0rc3](https://github.com/xiaotangyuan528/Mooncake/releases/tag/kvclient-mooncake-0.1.0rc3) 由 [Fork 流水线](https://github.com/xiaotangyuan528/Mooncake/actions/runs/50711954382)生成，镜像内 Store 需匹配接口提交 `80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c`。
- [部署说明](tc02-download.md)区分本次部署包的校验与站点的候选下载。仅公开下载可选择临时证书例外，同时要求独立可信清单摘要。使用例外时不可发布 RC。长期每日跟踪新版本需恢复可信 CA。

### 候选包交接 · 2026-12-18

两仓均使用 [UCM 官方 develop 的同一提交](https://github.com/ModelEngine-Group/unified-cache-management/commit/701d2b63bb624e520b3d1e24c2e08695233bf56a)。工作站通过只读选包入口再次下载两份候选，清单版本、源码提交及文件摘要核对通过。A2 仍只启动 TC-02，不下载 Mooncake 插件。

- [UCM Wheel 0.1.0rc9](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc9) 使用 [Fork 构建文件](https://github.com/xiaotangyuan528/unified-cache-management/tree/bacdd5aafde71102e9b1bb5c8ac5dac985d7ee30/.github/kvclient)。rc8、rc9 标签推送后未观察到原流水线触发，本轮通过[独立 ARM64 验证任务](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50245131295)构建。核对产物后上传至已有 rc9 标签的候选页。该结果不证明 UCM 标签自动出包已恢复。
- [Mooncake 插件 0.1.0rc2](https://github.com/xiaotangyuan528/Mooncake/releases/tag/kvclient-mooncake-0.1.0rc2) 由[插件仓工作流](https://github.com/xiaotangyuan528/Mooncake/actions/runs/50242151311)生成。接口版本为 `80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c`。两份产物均为候选，未执行周级放行。
- 出包工作站可执行 `python3 scripts/daily/delivery.py --config examples/nightly.json --both --verify` 做只读核对。仅在已授权的出包环境使用 `--build` 补齐缺包。A2 站点配置保持 `UCM_AUTO_BUILD=0`、`UCM_RC_PUBLISH=0`。

### A2 .8 安装与升级演练 · 2026-12-18

- [部署包与校验清单](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261218.8)使用[框架 8367a68](https://github.com/xiaotangyuan528/inference-regression/commit/8367a68f33de04725dd403ebd71d1fc750fea6ee)。已有 .7 站点下载 [update-tc02.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261218.8/update-tc02.pyz)，SHA-256 为 `b20ac41cc84fc8226c8b115ed250ce6cd9d60188d61c2f622f710a038732597b`。首次部署的完整包 SHA-256 为 `b14e4dc4793bea5199f0f5b07fb21767433a2f418b0de1289ad3a0f5060f8ef3`。
- Linux 隔离环境使用版本包内的实际代码和 Git 历史演练 .7 升 .8。更新前检查本机改动，重复执行保留站点配置、模型、镜像和服务单元。另验证自定义安装目录及服务路径、手动入口与指定版本入口。演练模拟了 ARM64 识别和 systemd，未在 A2 上启动定时器或外部通知。
- A2 当前用 `script`，只启用 TC-02，通知关闭。正常手动运行 `python3 daily.py run` 经过同一定时服务。限流时可用 `python3 daily.py run --case TC-02 --version 0.1.0rc9` 单独验证已核对的候选，保留独占 8 卡要求。这次指定版本的结果只供联调，不计入每日验收或 RC 放行。执行详情见[部署指南](nightly.md)。

### A2 .7 部署验证 · 2026-12-18

- [更新包](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261218.7/update-tc02.pyz)和完整包绑定[框架 68e8d2b](https://github.com/xiaotangyuan528/inference-regression/commit/68e8d2bba8a3d98b3b9eceaf863f954c17811069)。更新文件 SHA-256 为 `976babeced22f99164edce15da87878b0950ef1a72acd93bd79bfbeafc0b9a23`，完整包 SHA-256 为 `25016866e657381c8d9d5d04fab57bb5fa269bc27d0e1d200098cc6a097d84cc`。
- Linux Python 3.9.9 与 3.12 各通过同一套 249 项 Python 测试。模拟站点使用实际打包文件验证了首次安装、预检失败后修正模型路径、.5 和 .6 升级、同版复检和转交正式服务。升级前后核对了模型及镜像配置、服务单元、定时器和 YAML 依赖的摘要。系统服务、网络和设备为模拟，未修改 A2。
- 重新跑隔离 Docker 失败恢复演练。首次启动失败运行 `3d067667-bf65-4402-b255-0052540b1175`，耗时 4.091 秒，报告定位到缓存块分配失败。下一轮 `076a01d6-5455-46e6-97d5-bee9127c9b41` 复用同一测试环境，六步通过。两轮均观测到容器及模拟设备已释放。实际 A2 上请先核对两次启动的 KV 空间、逐层写入、外部命中与回读结果。

### A2 .7 发布文件回读 · 2026-12-18

- 从 [A2 部署预发布页](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261218.7)匿名下载全部 6 个文件并核对 SHA-256。[安装器 3fd3c6b](https://github.com/xiaotangyuan528/inference-regression/commit/3fd3c6bff29fd33c99cdf0fdf9d38276d1ebd475)在线下载及离线校验均通过。使用回读文件在 Python 3.9.9 隔离环境复跑了首次安装、.5 和 .6 更新及同版重入，服务、设备和网络为模拟，未开启定时器。
- 工作站以公开下载例外和随包清单摘要 `b39e17d89184ad0fe65be03cce8a9a4e641d58aff2a2afc438fc458c0c44981e` 实际选中 rc9 并核对 Wheel。使用错误摘要复测，在启动容器前阻断。共享卡脚本演练在保留旧锁时通过。正式入口仍以独占 8 卡的 TC-02 为准，现场通知关闭。
- 后续在 A2 宿主机从 [更新说明](tc02-download.md#更新已有站点)进入同一正式服务。以该机 `BATCH_REPORT` 指向的报告确认业务结果和资源回收。若上游提交或清单已变化，按新候选复核，禁止沿用旧摘要强行启动。

### 框架回归与历史实机结果

历史部署包见 [tc02-a2-20261218.8](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261218.8)。离线环境为 Linux x86_64、Python 3.12、Node.js 24、Docker 和 DSH。使用真实 Docker 和 DSH 程序，模型网关由本地模拟服务响应。设备、候选包、业务推理、缓存观测和通知由测试数据模拟。

| 验证项 | 证据 | 可得结论 |
|---|---|---|
| [离线回归](../scripts/check-daily-offline.sh) | 249 项 Python、17 项 Node.js、16 项 Docker 测试全部通过 | 覆盖配置解析、隔离、动作校验、报告复核和放行规则 |
| [用例扩展](../tests/test_case_suites.py) | 临时复制为 TC-06，清单按 TC-06、TC-02 排序，预览和 Python 回归通过 | 沿用已有执行能力时可只改测试目录。临时用例没有加入正式清单 |
| [DSH 逐步决策](../tests/dsh_loopback.py) | TC-02 运行 `f9915e4c-e67b-4d3e-8ea8-98f6e4bf8330` 有 7 次决策。临时扩展组 `d77b9086-2fd2-452b-895c-85f38173f3d5` 增加两次健康检查和自定义验收，共 10 次决策 | DSH 可根据不同步骤清单逐次选择任务并结束。已离线联跑两组，未连接真实模型网关 |
| 既往 A2 单卡 Docker 验证 | 脚本模式 `9905df01-05a6-472d-b50a-01fc9b68faab` 完成写入和重启回读，宿主机通知超时 | 仅证明当时的单卡场景 |
| TC-02 既往 A2 进展 | `ab85cf3a-a54b-4b3b-9e34-528c7bdb6a15` 下载、安装通过，服务启动未通过。FP8 单独推理预检随后通过 | 尚缺固定成品镜像下脚本模式、8 卡、真实逐层读写、定时触发及通知送达的完整证据。DSH 单独验证 |

另四组仍需目标机分别验证。首批只覆盖 KV Client＋FAKE，真实 ASU 盘框与正式版本评测单独安排。既往候选构建与下载证据保存在[历史记录](daily-evidence-history.md)。

### A2 部署包交付复核（2026-12-17）

[tc02-a2-20261217.2](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261217.2) 固定在 [cf44209](https://github.com/xiaotangyuan528/inference-regression/commit/cf442094e17f4820e5e64265d1292e122316df43)。保留旧版以便回退。本次交付验证不需要在绿区配置 GitHub 写入凭据。

- **取包。** [部署包](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.2/tc02-a2.tar)共 236,431,360 字节，[SHA-256](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.2/tc02-a2.tar.sha256) 为 `2a7f811359bf457ba9714e3753428f5c2420e46ea7a1d23e75ff2d52a21a9858`。未登录状态下完整回读，摘要一致。工作站单连接下载过慢，已停止该次下载。使用[本版分段下载工具](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.2/download-tc02-parts.py)执行 `python3 download-tc02-parts.py` 已成功取包并校验。该附件只传输文件，不参与定时运行。
- **还原。** 9 个内部文件通过校验。从包内 Git bundle 独立克隆，提交和分支一致，Git 完整性检查通过。在未预装 PyYAML 的隔离环境中使用包内解析器，预览发现 5 组，只启用 TC-02。
- **复测。** 还原后再次通过 198 项离线测试。Linux 本地 DSH 运行 `83e8060e-19ff-4526-8a4b-bf8fe49b2dbe` 和 `d4bc5ba5-3a78-42de-afd6-ae28efe32d38` 分别完成 7 和 10 次决策。补充的 Docker＋DSH 双组模拟联跑通过。模拟边界同上，A2 正式运行状态保持待验收。

### 首次部署入口（2026-12-17）

- [install.py](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.2/install.py) 是可单独下载的 Python 入口，[源码与测试](https://github.com/xiaotangyuan528/inference-regression/commit/2dea9f84d560908b4fb937b82c7fccf0e9acc918)独立于部署包。A2 首次运行 `python3 install.py`，自动取得并校验上面的固定包，调用原有安装器完成镜像、站点、系统服务和预检。跨区可先执行 `--download-only`，在 A2 复用同一命令。操作见[首次部署](tc02-download.md#1-首次部署)。
- 入口保持原有执行边界。安装不会启用定时器或发送通知。正式执行仍由 `kvclient-daily.service → nightly.py → matrix.py → run-a2-docker-daily.sh dsh` 进入固定镜像，由 DSH 逐步决策。安装提示 `CHECK_RESULT=ready` 只表示预检通过。
- 该分支新增 [11 项安装回归](../tests/test_first_install.py)。合计 176 项 Python、17 项 Node.js、16 项 Docker 测试通过。DSH 离线验证 TC-02 运行 ID 为 `fd7dbdeb-1630-4241-96eb-65a5a3a990cb`，临时扩展组为 `28822e8f-2038-4a83-98cd-f987421cc295`。隔离 Linux 环境用真实 Git bundle 和交互终端演练首次安装及同版复检，配置未变，未重复构建。安装演练中的 ARM64 设备、Docker 构建、systemd 和候选服务均为模拟，A2 正式验收进度未改变。

### 2026-12-17 · 模型迁移与安装前检查

- 首次安装在临时目录加载已校验的框架，默认从 `/data/models` 下定位 MiniMax-M2.7 FP8。显式配置始终优先。模型移动后只需修改站点的 `models["MiniMax-M2.7"]`。操作见[主机检查与修改位置](tc02-download.md#主机检查与修改位置)。
- 已部署站点和定时任务使用[同一套本机检查](../scripts/daily/host_paths.py)。只检查已启用用例实际需要的资源。先检查再选包，每组运行前复检。诊断结果写入 `summary.json`，缺项组不进入 DSH 业务流程。独立预检还检查网络入口，不发送模型或通知请求。
- [主机检查回归](../tests/test_site_preflight.py)覆盖旧地址、平铺目录、分片和分词器缺失、配置冲突、异常隔离及凭据保护。隔离 Linux 环境通过 198 项 Python、17 项 Node.js、16 项 Docker 测试。DSH 离线回环记录为 TC-02 `1e94fdc7-c98c-45c9-89da-5cdbeddc4054` 和临时扩展组 `50110951-455e-47df-aa3d-bb4b69767989`。真实 Docker 与 DSH 客户端的模拟批次通过，NPU、候选、模型和外部服务均为测试替身。A2 的实际目录、模型加载和定时执行尚未现场验收。

- [部署包 tc02-a2-20261217.3](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261217.3) 使用框架 [ed63b06](https://github.com/xiaotangyuan528/inference-regression/commit/ed63b0678893167498275790e04b056858b6bc78)，独立安装器固定部署包 SHA-256。隔离环境用该包演练了首次检查、首次安装、同版复检、模型移走后阻断、修改站点路径后恢复。演练使用真实离线包和 Git，模拟主机设备、Docker 构建、systemd 与外部服务。原 .2 版保留用于回退。

- [安装器 062c1a9](https://github.com/xiaotangyuan528/inference-regression/commit/062c1a96efcc93e3c54c6501edafb0cdd16f79f3) 已从公开 Release 回读。使用未登录的下载端执行 `--download-only`，再从生成的转移目录执行 `--verify-only`，两次均核对通过。包大小 236,472,320 字节，[SHA-256](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.3/tc02-a2.tar.sha256) 为 `09222bd28609894fe4e1d32b82a6819ddf0b146b73eadb3db283cae8086b7d3f`。两种目录布局均完成模拟安装前检查，包括权重直接存放在 `/data/models` 的情况。

### 站点编排与验收解耦 · 2026-12-17

- A2 发行包默认使用脚本。手动和定时入口读取同一份 `/etc/ucm-daily/nightly.json`，通过顶层 `mode` 选择策略。用例、镜像和候选包不随编排策略改变。镜像制作时的 DSH 断网自检无需访问模型网关。
- [运行证据](../scripts/daily/evidence.py)按控制器复核动作记录。[用例复核](../scripts/daily/case_evidence.py)检查计划、实际制品、业务断言和任务完成状态。通知读取统一批次结果，验收对照启用清单、设备和两轮收件证据。异常演练独立注入，任何模式均在取包和启动推理前停止。
- [候选来源](../config/sources.json)管理上游分支、两个 Fork 的工作流和标签。RC 范围和允许模式单独放在 [发布配置](../config/release.yaml)。当前脚本测试不触发周级发布。
- 隔离 Linux 中验证了两种编排策略，使用真实 Docker、模拟硬件和推理。绿区 A2 的 TC-02 运行、重启回读与实际通知仍需现场验证。

### 2026-12-17 · A2 宿主机 Python 3.9.9

- [上一版 .4](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261217.4) 的 240 项离线测试和公开下载校验已通过，但安装程序要求宿主机 Python 3.10 及以上。3.9.9 主机请使用 [新版安装说明](tc02-download.md)。
- 宿主机安装、配置和任务验收支持 Python 3.9，固定镜像内仍使用 CPython 3.12 安装 ARM64 Wheel。核对动作前检查 Workflow 长度，再逐项校验顺序和内容。下载错误即使没有响应体也保留原始状态和重试判断。
- 隔离 Linux 下，Python 3.9.9 通过 209 项 Python 测试。脚本模式使用真实 Docker 和容器内 Python 3.12 演练了 TC-02（`b08775d1-c5b1-4144-86b6-042942b4eb55`）及临时 TC-06（`ca9f67ef-2ed1-4e46-ac04-5efc8c90a641`）。演练模拟设备、候选、网络与推理，无法证明 A2 上的模型、缓存或通知已经通过。

### 版本交付与首次部署核对 · 2026-12-17

- [安装器 366bf56](https://github.com/xiaotangyuan528/inference-regression/commit/366bf56a0dcc2a644e432c1656775dc86b7dfc59) 固定[框架 bed332b](https://github.com/xiaotangyuan528/inference-regression/commit/bed332b77644f45ef4c22ad8f13b4181e0cdba06)。从 GitHub 未登录下载 .5 版，文件与发布前一致。[部署包校验值](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.5/tc02-a2.tar.sha256)为 `fa65cecf096cbe0cab67f0e19e7114dab4b592833a156207594d5ba112990f87`。
- 用公开下载的文件和 Python 3.9.9 模拟安装，核对镜像 ID、权重目录与 `--mode script` 一起使用时不会提示输入镜像或 DSH 密钥。同版复检、模型搬迁后的拦截与恢复均通过。手动入口已核对到 `systemctl start kvclient-daily.service`，系统服务与设备由测试替身提供。现场需要验证推理、逐层缓存和通知，单次手动运行无法证明定时器触发。
- 本次从 [UCM Fork 候选 0.1.0rc7](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc7) 实际下载并校验 Wheel，对应 UCM develop 提交 `1e04364c8c8c434da646546c911d4a0317ef14f8`。每日运行按当轮上游提交匹配候选，不固定使用 rc7。

## 05 下一步计划

### P0 五组用例接入每日看护

**最高优先级 · 2026-12-24**　[五组用例](../testcases/README.md)已有定义。通用[每日清单](../testcases/kvclient/suite.yaml)只启用 TC-02，现场 A5 已独立指派 TC-02 和 TC-01。其余三组先单独验证。

| 用例 | 引擎与 Connector | 模型 | 独立验证进度 | 固定镜像与每日接入 |
|---|---|---|---|---|
| TC-01 | vLLM-Ascend ＋ UCM | DeepSeek-V4.1-Flash | A5 整 Block 两轮独立试跑和双用例试跑均通过，写入 5/5、回读 6/6 | A5 已固定镜像并启用 |
| TC-02 | vLLM-Ascend ＋ UCM | MiniMax-M2.7 W8A8 | [A5 脚本模式 rc13](tc02-a5-trial.md)和 A5 Nightly 双用例试跑均通过，逐层写入 4/4、重启回读 6/6 | A5 已固定镜像并启用 |
| TC-03 | vLLM-Ascend ＋ Mooncake | GLM-5.3-Flash | [A5 首轮](a5-trials.md)写入 4/4、重启回读 5/5，保留镜像待复跑 | 待固定、待启用 |
| TC-04 | SGLang ＋ Mooncake | DeepSeek-V4.1-Flash | 旧 P250 成品在图捕获时编译失败，[新候选](a5-trials.md#triton-运行时编译)待验证启动、写入和重启预取 | 待固定、待启用 |
| TC-05 | SGLang ＋ UCM | GLM-5.3 | [A5 试跑包](a5-trials.md)已通过离线演练，待核对 W8A8 权重、实测集中写入与逐层加载 | 待固定、待启用 |

- [ ] **逐组跑通。** 五组均须实际经过 KV Client 和 FAKE，核对两次回答、缓存写入、重启后外部命中和加载证据。每组保留运行 ID、制品版本、配置及报告。预检通过不计入功能通过。
- [ ] **固定镜像。** 记录各组验证通过的 Docker 成品镜像完整 ID、引擎和运行依赖版本，复用同一镜像复跑。兼容且已验证的组合可共用镜像。模型权重由宿主机挂载，候选包独立更新。
- [ ] **接入每日看护。** 通过套件或站点配置接入其余三组，核对定时执行、逐组报告和批次汇总。五组都有通过记录后，才能报告五组看护全部通过。

**出包与看护并行。** 出包侧负责构建和发布。看护侧按版本核对清单和摘要、安装并执行验证。TC-01、TC-02、TC-05 使用 UCM ＋ KV Client Wheel。TC-03、TC-04 使用 [Mooncake 插件与匹配的 Store](../config/trial-candidates.json)。[独立试跑](a5-trials.md)已按用例分别选择 A5 Nightly 或固定插件，临时 Master 随试跑启动、退出。混合批次的每日取包和放行需要单独验证。

**2026-12-24 离线核对。** 隔离的 Linux x86_64 环境运行 `bash scripts/check-daily-offline.sh --dsh`，495 项 Python、17 项 Node 通过。DSH 本地回环分别完成 7 次和 12 次决策。TC-03、TC-04、TC-05 的公开启动包按 Script 模式通过 15 项验证，使用真实插件或 Wheel，模拟设备、Docker、引擎和存储。TC-04 另核对工具归档复用和重新下载两条命令路径。A5 ARM64 成品镜像、模型加载和 KV Client 读写仍需现场验证。详见[制品摘要和适配器检查](a5-trials.md#目前验证到哪一步)。

### 出包侧并行待办

- [ ] **本周待办（2026-12-21 至 12-27）**　[`kvclient-wheel.yml`](https://github.com/xiaotangyuan528/unified-cache-management/blob/a346c5ce5d024f258504f04a65e91eec69fb8310/.github/workflows/kvclient-wheel.yml) 已有 998 行，维护成本较高。参考 UCM 的做法拆分为多个文件，具体方案待定。

### A2 与 A5 能否共用一个 Wheel

**待领导讨论，2026-12-23**　建议先用同一份候选包做跨机型对照。若功能和性能均达标，每个源码版本只发布一个 UCM + KV Client FAKE Wheel，减少重复构建、版本管理和错包风险。各站点继续独立固定推理镜像、驱动要求和模型参数。

| 讨论项 | 当前情况与建议 |
|---|---|
| 为什么分包 | [当前编译配置](nightly-wheel.md#出包逻辑核对表)下，UCM 两端均开启 PIN。KV Client 在 A2 开启，A5 关闭。950PR 曾在带 PIN 的内存注册路径返回 `107000`，现有证据只覆盖当时的运行栈。 |
| 如何验证统一 | 优先评估 UCM 开启 PIN、KV Client 关闭 PIN 的组合。先在 A5 跑 TC-02，保留 Wheel、SHA-256、运行环境和报告。A2 恢复可用后，在独立试验中用同一文件复测，与 A2 原配置做同机对照。当前 Nightly 按芯片校验，跨机型试验单独安排，保留日常错包保护。 |
| 如何决策 | 确认目标机型、性能指标和允许回退幅度。核对推理答案、实际写入、重启回读、进程清理，再比较缓存读写耗时、吞吐和内存占用。达标后再统一版本、清单和选包规则。出现兼容或性能问题时继续分包。A3 若纳入范围，另补同包实测。 |

**本轮范围**　当前优先在 A5 验证余下三组。TC-01、TC-02、TC-05 使用 UCM Wheel，TC-03、TC-04 依赖独立 Mooncake 插件。A5 每日站点保持 TC-02 → TC-01，出包目标、定时器和发布门禁不变。机型统一与[FAKE 和真实 ASU 共包](kvclient-wheel-backends.md)分开评审。

### 站点部署与发布验收

已按[解耦审查与实施清单](daily-decoupling-review.md#9-问题清单与实施顺序)分离用例与环境、批次选包、镜像准备和结果验收。各项改造以离线回归和实机证据分开记录。

| 顺序 | 执行内容 | 完成依据 |
|---|---|---|
| 1. 固定 A2 环境 | 按[下载说明](tc02-download.md)核对版本和 SHA-256，准备镜像、8 卡、权重、证书和通知配置。仅 DSH 需要模型网关 | 实际镜像完整 ID 已固定，预览只启用 TC-02，正式预检通过 |
| 2. 跑通 TC-02 | 在 A2 用固定镜像、W8A8-QuaRot、TP8 和 `script` 运行，保留当轮输入与报告 | 两次回答均符合预期，逐层写入、重启后外部命中及加载完成有证据，报告可复核，设备已释放 |
| 3. 解耦对照 | 对照[独立分支清单](daily-decoupling-review.md#11-独立分支验证记录)复测相同版本与配置 | 生效配置与启动参数一致，同名权重可分别定位，独立组故障不阻断其余就绪组。对照第 2 步复测 |
| 4. 验收定时看护 | 按[验收流程](nightly.md#a2-验收操作)执行一次异常演练，让下一轮由定时器触发 | [验收报告](../scripts/daily/tc02_acceptance.py)核对系统日志、候选、任务执行记录、答案、缓存证据、资源释放和两次实际收件 |
| 5. 扩大范围 | 按[五组接入计划](#p0-五组用例接入每日看护)核对已验证的镜像和清单，复测单仓缺包和单组异常 | 其他可执行组继续运行，汇总能定位各组失败原因，下一批可恢复 |
| 6. 迁移和发布 | 在蓝区核对硬件和镜像兼容性，替换通知适配器，在授权环境演练出包与放行 | 同一套用例和入口运行。缺组、错包或证据不足阻断 RC，重复执行不重复发布 |

升级前保留原部署版本、镜像 ID 和站点配置。回退时先暂停定时触发，确认没有执行中的批次，再恢复匹配的版本和配置。保留历史报告，预检无误后恢复调度。

### A2 服务代理、下载校验与通知 · 2026-12-17

- A2 的 `batch.tysvjndq` 已识别固定镜像、TP8 和 214.33 GiB 的 MiniMax-M2.7 权重，通知探测失败。暂时关闭通知后，`batch.9mng8vkr` 报告 `NOTIFICATION=disabled`，服务解析 GitHub 域名失败。终端则在证书链检查处停止。两条路径要分别处理代理和信任链。
- [站点配置](tc02-download.md#已有站点的通知代理和证书)统一管理通知策略和宿主机 HTTPS 代理。默认验证证书。必要时可以只为公开取包设置例外并固定可信清单摘要。制品校验、业务判定和通知策略相互独立。此类批次不能用于 RC 放行或完整交付验收。
- 工作站访问 GitHub，两种证书策略均选中上游 `1e04364` 对应的 `0.1.0rc7` 并复核清单。下载的 Wheel 摘要为 `61108afcd5d90f1d6bb28e108d9471cbf64e9c843e03cb32497ed5624fa6f86f`。本次未在 A2 启动服务。
- Linux Python 3.9.9、真实 Docker 的脚本编排演练中，关闭通知并设置清单摘要，TC-02（`5f326f5d-7fba-4188-b082-5ef6d04b4e80`）和临时扩展组均完成，服务退出码为 0。用例输入、模型推理、硬件和候选源使用模拟数据。未调用 DSH 模型网关，未发送通知。
- [版本 .6](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261217.6) 的[安装器 d07b7d5](https://github.com/xiaotangyuan528/inference-regression/commit/d07b7d543b698472a54bb3d706ba07e5e70d1f5c)固定[框架 2c080d3](https://github.com/xiaotangyuan528/inference-regression/commit/2c080d326fd1281f77affcc3f320ea13f463f2f5)。匿名回读 6 个发布文件，完整包 SHA-256 为 `ec5842aed21a2a69d8c3b9bf92e6f01db55c97ad5c2ccfc8771394b00b3bd9cd`。部署包在线下载与离线核验均通过。
- 在 Python 3.9.9 隔离环境中用[增量包](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.6/update-from-5.bundle)将 .5 更新到 .6，核对服务单元、定时器、站点模型配置、YAML 依赖均未改变。复测设置通知、导入模拟代理、恢复证书校验及离线计划。两种证书策略均通过本地代理路由测试。另用模拟设备与服务完成首次安装、同版复检和手动触发转交。A2 上的代理可达性、完整推理和缓存结果仍以现场批次报告为准。

**2026-12-21 独立分支的运行目录**　站点模板为 [config/a2-site.json](../config/a2-site.json)，引擎启停在 [managed-task.sh](../tasks/daily/managed-task.sh)，DSH 网关在 [run-dsh.mjs](../scripts/daily/run-dsh.mjs)。示例目录只保留兼容入口和示例配置。50 项入口与安装相关测试通过。隐藏示例目录后，脚本计划正常生成，DSH CLI 回环再次通过，未使用生产模型服务。

**逐组隔离验证**　`nightly.py` 控制阶段，`candidate_inputs.py` 分仓暂存候选包，`batch_cases.py` 管理单组执行和汇总，`ascend_devices.py` 读取卡状态与退出后的资源证据，Docker 入口持有设备锁。独立分支在 Linux 上通过 307 项 Python 和 17 项 Node 校验，包括损坏的压缩包、无效参数、资源检查异常和双重失败。

**动作、证据与制品**　[动作目录](../tasks/daily/scenarios.py)负责顺序、日志和报告槽位。[Connector](../tasks/daily/connector_adapters.py)按引擎、读写方式声明最低证据，探测与结果复核共用这份约定。[制品定义](../tasks/daily/artifact_specs.py)负责文件名、摘要、安装任务和配套版本。309 项 Python 与 17 项 Node 测试通过，覆盖两种包、五组配置和旧 `ucm` 标识。

**归档复查与发布**　`daily.py report --batch batch.批次号 --verify` 只校对当轮执行快照、用例定义及可选的 `verify.py` 内容摘要。复查不会重跑脚本，也不授予发布权限。v2 站点按启用范围计算执行配置摘要。发布日期变更不会重写历史结论，现行规则与快照不符时拒绝放行。发布配置缺失时保留可执行用例结果，阻断发布并报告配置异常。通知渠道按端点协议选择代理，验收仍分别列出调度、服务回执与人工收件。

**部署与工具版本**　[工具版本清单](../scripts/daily/toolchain.json)统一提供 Node、DSH 和 wrapt 的版本及离线 SHA-256。[打包工具](../scripts/daily/package_tc02.py)从指定的干净提交构建，在独立输出目录生成安装器。仓库内 `install.py` 不写发布包摘要，首次安装从 Release 下载。升级包只接受[兼容版本](../config/upgrade-bases.json)或相同提交。`--model` 保留单组升级，`--case-model` 按启用的用例编号校验路径，有共享路径冲突时拒绝更新。
