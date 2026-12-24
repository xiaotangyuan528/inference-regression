# A5 单机试跑 TC-03、TC-04 和 TC-05

每个启动包只运行一组用例。试跑不改站点指派。通用套件只启用 TC-02，已部署的 A5 站点按 TC-02 → TC-01 执行。试跑采用 Script、8 卡共享、关闭通知和发布。三组都需要 KV Client 和 FAKE。用例通过后再固定成品镜像并申请接入每日看护。

## 选哪一组

| 启动包 | 组合与缓存验证 | 默认权重目录 | 试跑制品 |
|---|---|---|---|
| [TC-04](../testcases/kvclient/TC-04/README.md) · `run-tc04.pyz` | SGLang 950（12 月 16 日）、Mooncake、DeepSeek-V4.1-Flash，整 Block 卸载和重启预取 | `/home/models/DeepSeek-V4.1-Flash`，FP8 | Mooncake 插件 0.1.0rc4 |
| [TC-03](../testcases/kvclient/TC-03/README.md) · `run-tc03.pyz` | vLLM-Ascend 0.30.0-a5、Mooncake、GLM-5.3-Flash，逐层写入和重启加载 | `/home/models/GLM-5.3-Flash-w8a8-mxfp8` | Mooncake 插件 0.1.0rc4 |
| [TC-05](../testcases/kvclient/TC-05/README.md) · `run-tc05.pyz` | SGLang 950（12 月 16 日）、UCM、GLM-5.3，集中写入和重启后逐层加载 | `/home/models/GLM-5.3-w8a8`，ModelSlim | 当天公开的 A5 Nightly Wheel |

建议先试 TC-04，可以沿用 TC-01 已核对的权重。两组 GLM 目录为建议值，尚未核对现场文件。两组 Mooncake 使用[同一插件清单](../config/trial-candidates.json)，匹配 [Mooncake Store 源码](https://github.com/nrj868/Mooncake/tree/80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c)并启动本机临时 Master。它们的结论只覆盖该插件。TC-05 在线试跑在选包前通过可信 HTTPS 读取 GitHub 时间，以北京时间选择当天已发布的最高序号 A5 Nightly。报告的 `selectionClock` 记录样本时间，`selection.businessDate` 为取包日，`started` 保留主机时间。校时请求失败、当天缺包或来源校验失败，本轮记为未完成。此流程不调整宿主机时间，也不会补发构建。

## A5 单卡诊断与镜像选择

TC-04 上次运行 `fdc16643-a826-498b-b675-5f060db2695b` 已通过插件下载、安装和符号检查，在引擎启动阶段报 `aclrtGetMemInfo 107002`。同一台 A5、驱动 25.6.0、同一张 0 号卡，单独执行 `torch.npu.set_device(0)` 和 `torch.npu.mem_get_info(0)` 取得如下结果。

| 实测镜像 | 环境 | 不加载模型的结果 |
|---|---|---|
| TC-04 旧成品 `ddcb19c435d7` | SGLang B051、CANN 9.2.0、torch-npu 2.13.0 | 设备加载 `cann-hybm-compat.tar.gz` 时出现 `E39011`，设置设备返回 507033 |
| TC-01 成品 `c1fde765b9d7` | vLLM、CANN 9.3.0.P257、torch-npu 2.10.0.post7 | 可读取空闲量和总显存，分别为 131586052096 和 132338679808 字节 |

可以定位到设备初始化，尚不能区分软件包签名校验、解压、安装或其他环境差异。旧镜像仅保留用于对照。不要混用不同镜像中的 CANN 文件，也不要把 TC-01 成品当作 SGLang 镜像。

TC-04 和 TC-05 共用 [SGLang 昇腾镜像](https://ascend.github.io/sglang/) 的 950 ARM64 基础环境。已按摘要核对官方仓库中五个版本的 `memfabric-hybrid` 安装层。下表显示镜像中的 HYBM 文件 SHA-256 前 12 位。

| 版本 | memfabric-hybrid | HYBM 摘要 | 现场证据 |
|---|---|---|---|
| `cann9.2.0-950-B051` | 1.5.0.dev20261119 | `bdf766b2db1b` | 与 TC-04 初始化失败样本一致 |
| `cann9.2.0-950-B091` | 1.5.0.dev20261217 | `06ea849906c4` | 未实测 |
| **`cann9.3.0-950-20261216`** | **1.3.1** | **`58002122a796`** | **与 TC-01 单卡成功样本一致，选作试跑基础镜像** |
| `cann9.3.0.P250-950-20261222.post1` 和 `20261223` | 1.5.0.dev20261220 | `7ab14e119ee4` | 未实测 |

已核对该镜像的 Ubuntu 22.04.5、Python 3.12.16、Mooncake 0.3.14 及 SGLang 1.0.1.dev2351 源码层。动态加载、缓存和参数配置的 21 个文件与[源码提交](https://github.com/sgl-project/sglang/tree/8457f1b3bd02e32b6ff41371c77c70a63e3d1855)一致。TC-04 的 28 个、TC-05 的 21 个命令行选项均有对应字段。字段存在只说明版本提供该配置，组合能否运行仍需现场验证。

试跑镜像 ID 为 `sha256:8b61ddda9e9cf556389a54f1ba55fa024c4d38ccd980c219f9e44fdd611aa4e6`，ARM64 清单为 `sha256:0071fd7816359ce4ad8eb4a132b81442b9b23e5f75a9cbdea890970b9ce3db33`。镜像内 CANN 路径为 `cann-9.3.0-beta.2`，与 TC-01 的 P257 不同。两者 HYBM 文件的完整摘要均为 `58002122a796cd565f2870af0645ca22da4e43eb39d46e9648ae7696e4bbfc66`。这项比对只说明一个文件一致，不能推断驱动、算子和模型已经兼容。镜像层合计约 11.33 GiB，试跑复用本地已有层。采用完整镜像，不单独替换设备包。

## A5 后台验证

当前[试跑包 tc03-05-a5-20261224.2](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261224.2)来自框架提交 [`000fb4b5af1e`](https://github.com/xiaotangyuan528/inference-regression/commit/000fb4b5af1e9fe451029a8d42b4d5f1900076e7)。已从公开链接重新下载并比对三份启动包与清单。旧版 `20261224.1` 的 SGLang 仍是 B051，旧成品 `ddcb19c435d7` 只保留作问题对照。

下面的命令供 A5 宿主机 root 使用，要求 systemd 255 和已有的 `/etc/ucm-daily/daily.env`。它使用站点可信证书与代理，创建独立临时服务，退出终端后继续执行。不会安装或修改长期定时器。若正在执行正式看护或此前的单卡探测，先等待结束。避开每日 03:00 的看护时间。

末行的 `tc04` 选择用例。先按原样试跑 TC-04。只做单卡检查可改为 `tc04 --probe-device`。后续逐次改成 `tc03` 或 `tc05`，必要时在末尾加 `--model /绝对路径`。每次等上一组结束再启动下一组。

```bash
systemd-run --expand-environment=no --collect --unit=kvclient-a5-trial -p EnvironmentFile=/etc/ucm-daily/daily.env -p UMask=0077 /bin/bash -euo pipefail -c '
case "$1" in tc03|tc04|tc05) ;; *) exit 2;; esac
if systemctl is-active --quiet kvclient-daily.service tc04-sg93-probe.service; then echo "其他任务正在运行，稍后再试"; exit 2; fi
cd "$(mktemp -d /home/kv-trial.XXXXXXXX)"
export http_proxy="${http_proxy:-${https_proxy:-}}"
base=https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261224.2
kit=run-$1.pyz
shift
for f in SHA256SUMS "$kit"; do curl -q -fLsS --cacert "$UCM_CA_BUNDLE" --proto "=https" --proto-redir "=https" --retry 3 -o "$f" "$base/$f"; done
echo "b5043150349e532b1f3a84e985855ad4b2f322d895686867ff4fe8d4a60fcd0a  SHA256SUMS" | sha256sum -c -
grep -F "  $kit" SHA256SUMS | sha256sum -c -
exec /usr/bin/python3 -I -B -u "$kit" --image-cache /home/kvclient-image-cache "$@"
' trial tc04
```

出现 `Running as unit` 表示系统收到请求。可用下面的命令查看最近状态和本轮日志。

```bash
journalctl -u kvclient-a5-trial.service -n 60 --no-pager -o cat
```

每次启动都会输出新的 `TRIAL_WORK`。从本轮的 `TRIAL_WORK` 开始查看，避免把上次的结果当成本次结论。单卡检查成功只有 `DEVICE_PROBE=ready`。完整试跑需核对 `TRIAL_IMAGE`、`BATCH_REPORT`、`RUN_ID`、各步骤和两份业务报告，最终应看到 `DAILY_STATUS=passed` 和 `SERVICE_EXIT=0`。

| 附件 | SHA-256 |
|---|---|
| [run-tc03.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261224.2/run-tc03.pyz) | `02c37485c22c3a805202d4e0378746a87ee02adb3478c299d42d252a77ff1d0e` |
| [run-tc04.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261224.2/run-tc04.pyz) | `d8704cde885fce2547dcb0a5f3397cbb9c3d0cdf30c586d6bb7a5e8d24ea8f7e` |
| [run-tc05.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261224.2/run-tc05.pyz) | `f78e8415f780764e43da0fe18aea06110d29fce694cc7e62c6a5fcb9999a3601` |
| [SHA256SUMS](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261224.2/SHA256SUMS) | `b5043150349e532b1f3a84e985855ad4b2f322d895686867ff4fe8d4a60fcd0a` |

## 下载和试跑

在有权使用 Docker 的 Linux ARM64 宿主机上操作。需要 Python 3.9 及以上、Git、Bash、curl、tar、sha256sum、昇腾驱动和 npu-smi。模型权重从宿主机只读挂载。下载试跑附件时请核对发布页的 SHA-256 和框架版本。需要公司网关证书时，先将 `UCM_CA_BUNDLE` 指向可信 PEM 文件，并让下载命令通过 `--cacert` 使用同一文件。保留终端已有代理即可，无需读取站点密钥。

以下示例假设已下载并核对 `run-tc04.pyz`。使用其他用例时替换文件名和权重目录。以下是可以单独调用的检查与构建命令，均不启动模型。

```bash
python3 -u run-tc04.pyz --plan
python3 -u run-tc04.pyz --inspect-model
python3 -u run-tc04.pyz --probe-device --image-cache /home/kvclient-image-cache
python3 -u run-tc04.pyz --prepare-image --image-cache /home/kvclient-image-cache
```

- `--plan` 仅展开本组计划。核对 `enabledCases`、`selection` 和 `mode`。离线计划使用主机时间。TC-05 在线取包以 `TRIAL_NIGHTLY_DATE` 和批次报告为准。
- `--inspect-model` 仅检查本地模型。默认目录下会查找两级子目录。缺少默认量化目录时，也会在同名模型目录（`GLM-5.3-Flash` 或 `GLM-5.3`）中核对唯一匹配的权重。显式路径缺失、已有目录不完整或规格不符时不会替换路径。实际目录不同或存在多份有效权重时，用 `--model` 直接指定包含 `config.json` 的目录。后续执行也使用同一参数。
- `--probe-device` 按需下载并导入基础镜像，或通过 `--image` 核验已有成品。只用首张指定卡短暂读取显存，不读模型，不构建 Store，不启动 Master。检查 `DEVICE_PROBE=ready` 或 `TRIAL_WORK/device-probe.log`。
- `--prepare-image` 不读权重、不分配 NPU。缺少基础镜像时按 ARM64 摘要获取，镜像层中断可指向同一个 `--image-cache` 目录续传。缓存目录应由本人独占，避免并发写入。工具层首次构建还需下载工具归档，已有同版归档可传 `--tools-archive`。Mooncake 需要构建机能访问 Ubuntu 软件源和 GitHub，包括 pybind11 子模块。
- 保存输出中的完整 `TRIAL_IMAGE=sha256:...`。同一套 SGLang 基础镜像下，TC-04 成品含额外的 Mooncake Store，TC-05 使用单独成品。不要将基础镜像 ID 或 TC-02 的专用镜像传给其他用例。

```bash
read -r -p '粘贴 TRIAL_IMAGE 等号后的完整 ID ' image
python3 -u run-tc04.pyz --image "$image" --check &&
python3 -u run-tc04.pyz --image "$image"
```

在线 `--check` 及完整试跑会自动执行一次单卡检查，探测失败时不继续构建工具层、Store 或加载模型。`--check` 还可能构建镜像、启动临时 Master、检查设备和制品，预检不执行推理。资源有余量时可以直接运行 `python3 -u run-tc04.pyz --image-cache /home/kvclient-image-cache`。每次调用创建独立的 `TRIAL_WORK`，不覆盖 `/etc/ucm-daily`、系统服务或已有定时器。试跑期间避免与定时任务竞争设备。不要同时试跑多组。

## 显存和启动风险

1. vLLM 按总显存设置利用率上限。SGLang 950 的静态预算按可用显存估算，若最少空闲量低于最多空闲量的 90%，在预检阶段提示。两种方式均按最紧张的卡计算并默认预留 8 GiB。预算和设备快照会进入复核，启动时的通信和临时分配仍可能导致显存不足。
2. TC-03 对照 [GLM-5.3-Flash W8A8_MXFP8](https://www.modelscope.cn/models/Eco-Tech/GLM-5.3-Flash-w8a8-mxfp8) 的嵌套模型配置和量化描述核对。使用原生 A5 引擎，未启用 MiniMax 专用补丁。
3. TC-04 的注意力 DP8 和 EP8 复用同一组 8 卡。相同权重在 vLLM 通过检查，并不代表 SGLang 的模型加载或 Mooncake 预取已通过。
4. TC-05 参考 [GLM-5.3 W8A8](https://www.modelscope.cn/models/Eco-Tech/GLM-5.3-w8a8) 的 182 个分片，约 711.57 GiB，八卡均分约 89 GiB。按静态预算上限 0.85 估算，每卡至少需约 105 GiB 可用显存才能通过预算检查。[SGLang 参考部署](https://github.com/sgl-project/sglang/blob/8457f1b3bd02e32b6ff41371c77c70a63e3d1855/docs/docs/hardware-platforms/ascend-npus/model-deployment/tutorials/glm_5_3.mdx#L177-L218) 使用 TP16。本组按单机 TP8 试验，权重分配不均、通信和 KV 缓存还会增加实际开销。

## 验收和记录

从 `BATCH_REPORT` 进入批次报告，按 `DAILY_RUN` 和 `RUN_ID` 找到本轮目录。核对下载、安装、首次启动、写入、重启、回读均成功。两次最终答案均需符合参考答案，必须在重启后实际读取本轮 FAKE 新文件，并且无相关读写错误。保留 `output/write` 和 `output/readback` 的业务报告、原始证据及两阶段引擎日志。

| 组别 | 必查证据 |
|---|---|
| TC-03 | 至少两个不同层的保存、提交成功、外部前缀命中增量和逐层加载。提交按层号与键数匹配前序保存记录，每条记录只使用一次。按本次请求对应的 AscendStore 日志核验请求字节数与返回字节数。 |
| TC-04 | Direct Linker 有真实的 `batch_set_v2` 调用，每个池的逐键写入结果完整且全部成功，预取完成并读到本轮 FAKE 文件。空任务和卸载统计数均不足以通过。 |
| TC-05 | 两次启动的 `*-argv.json` 和 `*-ucm.yaml` 都匹配本轮缓存路径。检查集中卸载和 8 个 rank 各 78 层加载完成。提交或等待失败时保留 `direct-io-error`，后续成功也不能抵消。 |

只有两阶段业务报告、运行及批次复核全部成功后，再记录用例 ID、运行 ID、模型路径与版本、镜像 ID、引擎及插件或 Wheel 版本和摘要。复用同一成品镜像复跑后再更新站点指派。共享联调不用于 RC 放行。

## 目前验证到哪一步

在隔离的 Linux x86_64 环境使用真实启动包、Git bundle、[Mooncake 插件 0.1.0rc4](https://github.com/xiaotangyuan528/Mooncake/releases/tag/kvclient-mooncake-0.1.0rc4)和 [A5 Nightly 20261224002](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51493390931)进行离线回归。每组覆盖计划、权重预检、设备探测成功、注入 E39011、准备镜像、复用镜像预检和完整六步 Script，共 21 个场景。公开附件重新下载后，21 个场景再次通过。另对上方后台命令分别传入三个用例名，模拟 systemd、下载、Docker 和设备边界，确认三次均走到 Script 写入、重启和回读。设备、模型推理、时钟响应和 Store 读写仍使用替身。全量离线回归通过 504 项 Python 和 17 项 Node 测试，DSH 本地回环分别完成 7 次和 12 次决策。

### 适配接口复核

| 用例 | 离线核对内容 |
|---|---|
| TC-03 | 从原生镜像提取 [vLLM-Ascend 分层读写和日志方法](https://github.com/vllm-project/vllm-ascend/blob/c09d3e20b9c45c80b34ae3781440d90904a44023/vllm_ascend/distributed/kv_transfer/kv_pool/ascend_store/kv_transfer.py)。正常写入及回读两种接受，读写各自的少传字节、负值、缺日志与保存提交失败共七种拒绝。 |
| TC-04 | 用 [950 镜像中的动态加载器](https://github.com/sgl-project/sglang/blob/8457f1b3bd02e32b6ff41371c77c70a63e3d1855/python/sglang/srt/mem_cache/unified_cache/linker_factory.py)和 [Mooncake Direct Linker](https://github.com/sgl-project/sglang/blob/8457f1b3bd02e32b6ff41371c77c70a63e3d1855/python/sglang/srt/mem_cache/storage/mooncake_store/mooncake_direct_linker.py) 的卸载与预取队列逻辑。无写入任务的进程返回成功未计有效写入。实际期望 176 字节时，176 通过，175 和空结果记录加载错误。 |
| TC-05 | 用同版动态加载器及 24 日 Wheel 中的 `UcmDirectLinker` 和 `UcmDirectStoreAdapter` 校验配置、提交、等待。模拟 8 个 rank 各 1 次批量卸载、78 层加载，总计 632 条完成事件。等待抛错和空任务均未追加成功记录。8 次等待异常均有失败证据。 |

### TC-03、TC-04 的 Mooncake 构建与插件复核

| 检查项 | 离线结果 |
|---|---|
| 镜像打包路径 | 按[构建脚本](../docker/mooncake/build-store.sh)的选项，在固定 Store 提交、pybind11 子模块和 yalantinglibs 源码上生成 Linux ARM64 目标，再运行 `ninja -n mooncake_master store engine`。脚本复制的 8 个二进制文件均有生成目标，另 3 个 Python 文件均存在。使用交叉配置和替代的 CANN、系统依赖，未执行编译和链接。 |
| 插件接口 | 校验 rc4 归档摘要 `2312f8b693b417cab8f6e2dcd793a5265e9ab74401d994a078df6357d9c5f892`。按[固定头文件](https://github.com/nrj868/Mooncake/blob/80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c/mooncake-store/include/storage/external/external_store_plugin.h)核对 ARM64 插件入口和 11 个回调指针。旧 TC-04 已通过插件符号检查，仍需新环境中的读写验证。 |
| 与 A5 已通过版本的关系 | rc4 插件和[TC-02 的 rc13 Wheel](tc02-a5-trial.md)均取自 KV Client 提交 `9ab97778`。两个包中 `libkv_client.so`、`libkv_metrics.so`、`libkv_transport.so` 的 `.text` 逐库一致，22 个 ACL 依赖相同，均使用 `aclrtHostRegister`。仅 metrics 库整文件相同。两组 Mooncake 仍需分别验证初始化。 |
| 镜像依赖 | vLLM-Ascend 和 SGLang 两个锁定镜像的 Ubuntu 22.04 基础层均覆盖上述插件及配套库要求的 23 个系统运行库版本标记。SGLang 的镜像清单、配置、Ubuntu 基础层、Mooncake 包层和 SGLang 源码层已按摘要核验。 |

TC-04 的旧 B051 镜像已在 A5 构建，启动阶段未完成。12 月 16 日版仅完成离线核对。三组仍需分别完成实机读写和复跑。启动包不改每日清单，DSH 真网关不在本次验收范围内。

源码入口为 [打包](../scripts/daily/package_trial.py)、[单组入口](../scripts/daily/manual_trial.py)、[Mooncake 环境](../scripts/daily/trial_mooncake.py)、[引擎适配](../tasks/daily/engine_adapters.py)、[证据复核](../scripts/daily/case_evidence.py)。回归覆盖[用例与证据](../tests/test_a5_trials.py)、[单卡检查](../tests/test_a5_trial_device.py)和[镜像及临时服务](../tests/test_a5_trial_support.py)。
