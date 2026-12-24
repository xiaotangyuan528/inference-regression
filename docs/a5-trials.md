# A5 单机试跑 TC-03、TC-04 和 TC-05

每个启动包只运行一组用例。试跑不改站点指派。通用套件只启用 TC-02，已部署的 A5 站点按 TC-02 → TC-01 执行。试跑采用 Script、8 卡共享、关闭通知和发布。三组都需要 KV Client 和 FAKE。用例通过后再固定成品镜像并申请接入每日看护。

## 选哪一组

| 启动包 | 组合与缓存验证 | 默认权重目录 | 试跑制品 |
|---|---|---|---|
| [TC-04](../testcases/kvclient/TC-04/README.md) · `run-tc04.pyz` | SGLang B051、Mooncake、DeepSeek-V4.1-Flash，整 Block 卸载和重启预取 | `/home/models/DeepSeek-V4.1-Flash`，FP8 | Mooncake 插件 0.1.0rc4 |
| [TC-03](../testcases/kvclient/TC-03/README.md) · `run-tc03.pyz` | vLLM-Ascend 0.30.0-a5、Mooncake、GLM-5.3-Flash，逐层写入和重启加载 | `/home/models/GLM-5.3-Flash-w8a8-mxfp8` | Mooncake 插件 0.1.0rc4 |
| [TC-05](../testcases/kvclient/TC-05/README.md) · `run-tc05.pyz` | SGLang B051、UCM、GLM-5.3，集中写入和重启后逐层加载 | `/home/models/GLM-5.3-w8a8`，ModelSlim | 当天公开的 A5 Nightly Wheel |

建议先试 TC-04，可以沿用 TC-01 已核对的权重。两组 GLM 目录为建议值，尚未核对现场文件。两组 Mooncake 使用[同一插件清单](../config/trial-candidates.json)，匹配 [Mooncake Store 源码](https://github.com/nrj868/Mooncake/tree/80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c)并启动本机临时 Master。它们的结论只覆盖该插件。TC-05 以启动时的宿主机时钟折算北京时间选择当天 A5 包，机器时钟跨日偏差会影响选包。缺包、摘要或来源不符时本轮未完成。

## A5 后台验证 TC-04

已配置可信 CA 和代理的 A5 宿主机可以直接使用下方命令。在同一台机器上只运行一份，先确认没有其他 TC-04 试跑。使用独立的临时服务，退出终端后继续运行，服务器重启后不会自动重跑。正式站点的服务、排期和用例列表保持原样。

以下示例适用于现场的 systemd 255。[关闭 systemd 的变量展开](https://man7.org/linux/man-pages/man1/systemd-run.1.html)后，由 Bash 处理代理和参数。没有本地工具归档时会下载已固定版本的工具。已有归档时，将示例中的 `a=""` 改为 `a=/实际路径/tools.tar`，程序仍会核对摘要。

```bash
systemd-run --expand-environment=no --collect --unit=tc04-a5-verification -p EnvironmentFile=/etc/ucm-daily/daily.env -p UMask=0077 /bin/bash -eu -c '
cd "$(mktemp -d /home/tc04-start.XXXXXXXX)"
export http_proxy="${http_proxy:-${https_proxy:-}}"
curl -q -fLsS --cacert "$UCM_CA_BUNDLE" --proto "=https" --proto-redir "=https" --retry 3 -o run-tc04.pyz https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261224.1/run-tc04.pyz
echo "a80402f1a19cb70acfcfa099b6f2de5462a476dd8adce5ad7e446dafcd637a1e  run-tc04.pyz" | sha256sum -c -
a=""
args=()
if test -s "$a"; then args=(--tools-archive "$a"); fi
exec /usr/bin/python3 -I -u run-tc04.pyz --model /home/models/DeepSeek-V4.1-Flash/deepseek-ai/DeepSeek-V4___1-Flash --image-cache /home/kvclient-image-cache "${args[@]}"
'
```

`Running as unit` 表示服务已提交。下面的命令可以查看执行结果。

```bash
journalctl -u tc04-a5-verification.service -n 80 --no-pager -o cat
```

核对本轮的 `TRIAL_IMAGE`、`BATCH_REPORT`、`RUN_ID` 和 `DAILY_STATUS`。只有 `TC-04` 返回 0、`DAILY_STATUS=passed`、`SERVICE_EXIT=0` 且写入和回读证据全部通过，才能记录为本次试跑成功。若日志停在 `prepare-store.sh` 的安装环节，先确认已使用修复版启动包。修复前的 [20261223.1](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261223.1) 可在 APT 下载完依赖后以 100 退出。新版用 APT 下载完整依赖集，在构建层及成品层用 `dpkg --install` 安装本地文件。无需在宿主机上安装这些包。

## 下载和试跑

在有权使用 Docker 的 Linux ARM64 宿主机上操作。需要 Python 3.9 及以上、Git、Bash、curl、tar、sha256sum、昇腾驱动和 npu-smi。模型权重从宿主机只读挂载。下载[试跑附件](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261224.1)时核对发布页的 SHA-256。需要公司网关证书时，先将 `UCM_CA_BUNDLE` 指向可信 PEM 文件，并让下载命令通过 `--cacert` 使用同一文件。保留终端已有代理即可，无需读取站点密钥。

以下示例假设已下载并核对 `run-tc04.pyz`。使用其他用例时替换文件名和权重目录。各模式独立，只有最后一步启动模型。

```bash
python3 -u run-tc04.pyz --plan
python3 -u run-tc04.pyz --inspect-model
python3 -u run-tc04.pyz --prepare-image --image-cache /home/kvclient-image-cache
```

- `--plan` 仅展开本组计划。核对 `enabledCases`、`selection` 和 `mode`。
- `--inspect-model` 仅检查本地模型。默认目录下会查找两级子目录。实际目录不同或存在多份有效权重时，用 `--model` 直接指定包含 `config.json` 的目录。后续执行也使用同一参数。
- `--prepare-image` 不读权重、不分配 NPU。缺少基础镜像时按 ARM64 摘要获取，镜像层中断可指向同一个 `--image-cache` 目录续传。缓存目录应由本人独占，避免并发写入。工具层首次构建还需下载工具归档，已有同版归档可传 `--tools-archive`。Mooncake 需要构建机能访问 Ubuntu 软件源和 GitHub，包括 pybind11 子模块。
- 保存输出中的完整 `TRIAL_IMAGE=sha256:...`。同一套 SGLang 基础镜像下，TC-04 成品含额外的 Mooncake Store，TC-05 使用单独成品。不要将基础镜像 ID 或 TC-02 的专用镜像传给其他用例。

```bash
read -r -p '粘贴 TRIAL_IMAGE 等号后的完整 ID ' image
python3 -u run-tc04.pyz --image "$image" --check &&
python3 -u run-tc04.pyz --image "$image"
```

`--check` 可能构建镜像、启动临时 Master、检查设备和制品，预检不执行推理。资源有余量时可以直接运行 `python3 -u run-tc04.pyz --image-cache /home/kvclient-image-cache`。每次调用创建独立的 `TRIAL_WORK`，不覆盖 `/etc/ucm-daily`、系统服务或已有定时器。试跑期间避免与定时任务竞争设备。不要同时试跑多组。

## 显存和启动风险

1. vLLM 按总显存设置利用率上限。SGLang B051 的静态预算按可用显存估算，若最少空闲量低于最多空闲量的 90%，在预检阶段提示。两种方式均按最紧张的卡计算并默认预留 8 GiB。预算和设备快照会进入复核，启动时的通信和临时分配仍可能导致显存不足。
2. TC-03 对照 [GLM-5.3-Flash W8A8_MXFP8](https://www.modelscope.cn/models/Eco-Tech/GLM-5.3-Flash-w8a8-mxfp8) 的嵌套模型配置和量化描述核对。使用原生 A5 引擎，未启用 MiniMax 专用补丁。
3. TC-04 的注意力 DP8 和 EP8 复用同一组 8 卡。相同权重在 vLLM 通过检查，并不代表 SGLang 的模型加载或 Mooncake 预取已通过。
4. TC-05 参考 [GLM-5.3 W8A8](https://www.modelscope.cn/models/Eco-Tech/GLM-5.3-w8a8) 的 182 个分片，约 711.57 GiB，八卡均分约 89 GiB。按静态预算上限 0.85 估算，每卡至少需约 105 GiB 可用显存才能通过预算检查。[SGLang 参考部署](https://github.com/sgl-project/sglang/blob/2e4eebbc580228a41622b35b9e73b92d574b2714/docs/docs/hardware-platforms/ascend-npus/model-deployment/tutorials/glm_5_3.mdx#L177-L218) 使用 TP16。本组按单机 TP8 试验，权重分配不均、通信和 KV 缓存还会增加实际开销。

## 验收和记录

从 `BATCH_REPORT` 进入批次报告，按 `DAILY_RUN` 和 `RUN_ID` 找到本轮目录。核对下载、安装、首次启动、写入、重启、回读均成功。两次最终答案均需符合参考答案，必须在重启后实际读取本轮 FAKE 新文件，并且无相关读写错误。保留 `output/write` 和 `output/readback` 的业务报告、原始证据及两阶段引擎日志。

| 组别 | 必查证据 |
|---|---|
| TC-03 | 两个以上不同层的保存、提交成功、外部前缀命中增量和逐层加载。按本次请求对应的 AscendStore 日志核验请求字节数与返回字节数。 |
| TC-04 | Direct Linker 卸载计数实际增加、卸载完成、预取完成并读到本轮 FAKE 文件。提交任务、仅命中本地缓存均不足以通过。 |
| TC-05 | 两次启动的 `*-argv.json` 和 `*-ucm.yaml` 都匹配本轮缓存路径。检查集中卸载和 8 个 rank 各 78 层加载完成。 |

只有两阶段业务报告、运行及批次复核全部成功后，再记录用例 ID、运行 ID、模型路径与版本、镜像 ID、引擎及插件或 Wheel 版本和摘要。复用同一成品镜像复跑后再更新站点指派。共享联调不用于 RC 放行。

## 目前验证到哪一步

2026-12-24 更新[三份独立启动包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261224.1)，均来自[同一份框架代码](https://github.com/xiaotangyuan528/inference-regression/commit/643913189559132db973e13735c5be0cd693518d)。下列值来自发布后通过公开链接重新下载的文件，已与打包记录和发布附件摘要逐个比对。

| 文件 | SHA-256 |
|---|---|
| [run-tc03.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261224.1/run-tc03.pyz) | `6a17fcad3cb5d6ae74491330ed2038a85cd756b6396450dec9a6e5cde2c81e59` |
| [run-tc04.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261224.1/run-tc04.pyz) | `a80402f1a19cb70acfcfa099b6f2de5462a476dd8adce5ad7e446dafcd637a1e` |
| [run-tc05.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261224.1/run-tc05.pyz) | `5b22b10946e376317bfb8fdc2ac314c02611ab8108d240abe1e63874b05dfb35` |
| [SHA256SUMS](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261224.1/SHA256SUMS) | `dcd6f772b97a7711c16591e0dcb43a48d7641232df5318c5dd3462bb112d1d44` |

隔离的 Linux x86_64 环境使用真实启动包、Git bundle、[Mooncake 插件 0.1.0rc4](https://github.com/xiaotangyuan528/Mooncake/releases/tag/kvclient-mooncake-0.1.0rc4)和 [A5 Nightly 20261223001](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51242292545)。三组分别完成计划、权重预检、成品镜像准备、现场预检和六步 Script 模拟执行。旧版已演练 Docker 中断，三组都返回未完成。新版从公开地址下载后重跑 15 项正常路径，并对 TC-04 的 Bash 入口分别模拟复用和下载工具归档，两条路径均完成六步。证书只读挂载和代理传递已核对。设备、镜像构建、模型推理与存储 I/O 为模拟，不能计入真机通过。

另外单独调用了下列版本中的 Python 方法，底层传输返回值由测试控制。用于核对框架是否读懂真实引擎输出。

| 组别 | 代码和实测边界 |
|---|---|
| TC-03 | 从原生镜像提取 [vLLM-Ascend 分层读写和日志方法](https://github.com/vllm-project/vllm-ascend/blob/c09d3e20b9c45c80b34ae3781440d90904a44023/vllm_ascend/distributed/kv_transfer/kv_pool/ascend_store/kv_transfer.py)。正常写入及回读两种接受，读写各自的少传字节、负值、缺日志与保存提交失败共七种拒绝。 |
| TC-04 | 用 [B051 动态加载器](https://github.com/sgl-project/sglang/blob/2e4eebbc580228a41622b35b9e73b92d574b2714/python/sglang/srt/mem_cache/unified_cache/linker_factory.py)和 [Mooncake Direct Linker](https://github.com/sgl-project/sglang/blob/2e4eebbc580228a41622b35b9e73b92d574b2714/python/sglang/srt/mem_cache/storage/mooncake_store/mooncake_direct_linker.py) 的卸载与预取队列逻辑。无写入任务的进程返回成功未计有效写入。实际期望 176 字节时，176 通过，175 和空结果记录加载错误。 |
| TC-05 | 用 B051 动态加载器及 23 日 Wheel 中的 `UcmDirectLinker` 和 `UcmDirectStoreAdapter` 校验配置、提交、等待。模拟 8 个 rank 各 1 次批量卸载、78 层加载，总计 632 条完成事件。等待抛错和空任务均未追加成功记录。 |

### TC-03、TC-04 的 Mooncake 构建与插件复核

| 检查项 | 2026-12-23 离线结果 |
|---|---|
| 镜像打包路径 | 按[构建脚本](../docker/mooncake/build-store.sh)的选项，在固定 Store 提交、pybind11 子模块和 yalantinglibs 源码上生成 Linux ARM64 目标，再运行 `ninja -n mooncake_master store engine`。脚本复制的 8 个二进制文件均有生成目标，另 3 个 Python 文件均存在。使用交叉配置和替代的 CANN、系统依赖，未执行编译和链接。 |
| 插件接口 | 校验 rc4 归档摘要 `2312f8b693b417cab8f6e2dcd793a5265e9ab74401d994a078df6357d9c5f892`。按[固定头文件](https://github.com/nrj868/Mooncake/blob/80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c/mooncake-store/include/storage/external/external_store_plugin.h)核对 ARM64 插件入口和 11 个回调指针。仍需实际加载并执行读写。 |
| 与 A5 已通过版本的关系 | rc4 插件和[TC-02 的 rc13 Wheel](tc02-a5-trial.md)均取自 KV Client 提交 `9ab97778`。两个包中 `libkv_client.so`、`libkv_metrics.so`、`libkv_transport.so` 的 `.text` 逐库一致，22 个 ACL 依赖相同，均使用 `aclrtHostRegister`。仅 metrics 库整文件相同。两组 Mooncake 仍需分别验证初始化。 |
| 镜像依赖 | vLLM-Ascend 和 SGLang 两个锁定镜像的 Ubuntu 22.04 基础层均覆盖上述插件及配套库要求的 23 个系统运行库版本标记。SGLang 的镜像清单、配置、Ubuntu 基础层、Mooncake 包层和 SGLang 源码层已按摘要核验。 |

TC-04 已在 A5 构建试跑镜像，批次返回未完成。三组仍需分别完成实机读写和复跑。启动包不改每日清单，DSH 真网关不在本次验收范围内。

源码入口为 [打包](../scripts/daily/package_trial.py)、[单组入口](../scripts/daily/manual_trial.py)、[Mooncake 环境](../scripts/daily/trial_mooncake.py)、[引擎适配](../tasks/daily/engine_adapters.py)、[证据复核](../scripts/daily/case_evidence.py)。回归覆盖[用例与证据](../tests/test_a5_trials.py)和[镜像及临时服务](../tests/test_a5_trial_support.py)。
