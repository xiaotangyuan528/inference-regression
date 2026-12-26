# A5 单机试跑 TC-03、TC-04 和 TC-05

每个启动包只运行一组用例。试跑不改站点指派。当前 A5 正式计划为 TC-01 → TC-02 → TC-03，TC-04、TC-05 在独立分支试跑。试跑采用 Script、8 卡共享、关闭通知和发布。三组都需要 KV Client 和 FAKE。用例通过后再固定成品镜像并申请接入每日看护。

TC-04 使用独立[试跑包 `tc04-a5-20261226.1`](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc04-a5-20261226.1)，固定提交 [`aab0e2c3a207`](https://github.com/xiaotangyuan528/inference-regression/commit/aab0e2c3a20773eff693bdf9a4e1ca214f0f4a47)。TC-03、TC-05 和模型检查工具继续使用[试跑版本 `tc03-05-a5-20261226.1`](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261226.1)，对应 [`55749169a252`](https://github.com/xiaotangyuan528/inference-regression/commit/55749169a252e8f4c453989e3ce690c4148c80c2)。下表中的文件均已从公开地址下载核对。保留 `/home/kvclient-image-cache`，同一个缓存目录同时只运行一个下载任务。

| 下载文件 | SHA-256 |
|---|---|
| [TC-04 SHA256SUMS](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc04-a5-20261226.1/SHA256SUMS) | `3c70dc447c6f21c3298b95cd1f45b316b7a4d9c7b51b338ad348b2430a5baae9` |
| [其余三个文件的 SHA256SUMS](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261226.1/SHA256SUMS) | `78518eecb30bdfc0f613c38fd9b5508813f43f7b304b7c9a94149e30dcc355a3` |
| [check-models.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261226.1/check-models.pyz) | `46cb0b851eb849416d32acfc0cf5f4d73d2df686421b6def6116e3cfe7f0526b` |
| [run-tc03.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261226.1/run-tc03.pyz) | `2220b123a7965287c58d81e26b99c2b08185ff963bfe60864eedc56729e41581` |
| [run-tc04.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc04-a5-20261226.1/run-tc04.pyz) | `da6861f8eac41f956d286c39b8ab194b647c5c8102be53b7aa7a380c0d855d93` |
| [run-tc05.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261226.1/run-tc05.pyz) | `4de3cc189a6b51287c2a002d69388b3ff8ed77e2c5dfa39af4841cd6af00c11e` |

## 选哪一组

| 启动包 | 组合与缓存验证 | 默认权重目录 | 试跑制品 |
|---|---|---|---|
| [TC-03](../testcases/kvclient/TC-03/README.md) · `run-tc03.pyz` | vLLM-Ascend 0.30.0-a5、Mooncake、GLM-5.3-Flash，逐层写入和重启加载 | `/home/models/GLM-5.3-Flash-w8a8-mxfp8` | Mooncake 插件 0.1.0rc4 |
| [TC-04](../testcases/kvclient/TC-04/README.md) · `run-tc04.pyz` | SGLang 950 P250（12 月 24 日，Torch 2.13）、Mooncake、DeepSeek-V4.1-Flash，整 Block 卸载和重启预取 | `/home/models/DeepSeek-V4.1-Flash`，FP8 | Mooncake 插件 0.1.0rc4 |
| [TC-05](../testcases/kvclient/TC-05/README.md) · `run-tc05.pyz` | SGLang 950 P250（12 月 24 日，Torch 2.13）、UCM、GLM-5.3，集中写入和重启后逐层加载 | `/home/models/GLM-5.3-w8a8`，ModelSlim | 当天公开的 A5 Nightly Wheel |

TC-03、TC-04 均已在 A5 实机跑通。TC-04 与 TC-01 共用 DeepSeek 权重，本站点路径为 `/home/models/DeepSeek-V4.1-Flash/deepseek-ai/DeepSeek-V4___1-Flash`。TC-05 选择完整版 GLM-5.3 的 ModelSlim W8A8 导出，保留整个模型目录。两组 Mooncake 使用[同一插件清单](../config/trial-candidates.json)，匹配 [Mooncake Store 源码](https://github.com/nrj868/Mooncake/tree/80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c)并启动本机临时 Master。它们的结论只覆盖该插件。TC-05 在线试跑在选包前通过可信 HTTPS 读取 GitHub 时间，以北京时间选择当天已发布的最高序号 A5 Nightly。报告的 `selectionClock` 记录样本时间，`selection.businessDate` 为取包日，`started` 保留主机时间。校时请求失败、当天缺包或来源校验失败，本轮记为未完成。此流程不调整宿主机时间，也不会补发构建。

### TC-04 的 A5 首轮通过记录

2026-12-26，`batch.db2x4gsb` 通过。运行 `c62ff361-899e-46a3-a734-f6ffc17674f4` 使用 SGLang、DeepSeek-V4.1-Flash 和 Mooncake Direct Linker，按 Script 在 A5 共享八卡上执行。`daily.py report --verify` 返回 `verified` 和 `caseStatus=passed`，功能证据和资源释放都含 TC-04，退出码 0。独立试跑 `trial=true`，未通知、未发布 RC。

| 现场证据 | 结果 |
|---|---|
| 框架与配置 | [`aab0e2c3a207`](https://github.com/xiaotangyuan528/inference-regression/commit/aab0e2c3a20773eff693bdf9a4e1ca214f0f4a47)，`plan.json` 记录 `HCCL_BUFFSIZE=256`、`DEEPEP_HCCL_BUFFSIZE=1800` |
| `image-id.txt` | `sha256:540e82f841f3124cd5a7aa42c2dc859ef54e82ce9a7edef8b862e201f44ee106`，与上次图捕获失败的 `batch.fpj9x77p` 相同 |
| `output/mooncake-result.json` | 昇腾 ARM64、FAKE、`0.1.0rc4`，摘要 `2312f8b693b417cab8f6e2dcd793a5265e9ab74401d994a078df6357d9c5f892`，KV Client `9ab97778d52d349bc8d257a4ab346fe7ebd91959`，Mooncake `80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c` |
| `output/write/test-report.json` | 4/4，答案正确、生成新 FAKE 对象、连接器证据有效、无缓存错误 |
| `output/readback/test-report.json` | 5/5，重启后读取本轮写入的对象、观测到外部预取、答案正确、连接器证据有效、无缓存错误 |

六步耗时依次为校验候选包 0.188 秒、安装 0.770 秒、首次启动 437.872 秒、写入 36.065 秒、重启 223.386 秒、回读 1.879 秒，合计 700.160 秒，不含编排和清理。归档根为 `/home/kvclient-daily/trials/run.noYzRRbl/tc04-a5.fjmziv06/reports/ucm-daily/`，批次报告为 `batch.db2x4gsb/summary.json`，用例输出位于 `daily.rpSwQcAO/c62ff361-899e-46a3-a734-f6ffc17674f4/output/`。

后续接入正式站点前，复用同一成品再跑一轮，分别保留两次证据。本轮没有改变每日看护清单。

### TC-03 的 A5 首轮凭据

2026-12-25，独立 Script 用例 `a34a45f5-8676-4666-b070-c5a8ce14d097` 通过。现场使用 [12 月 24 日第二版启动包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc03-05-a5-20261224.2)，GLM-5.3-Flash 的文本部分为 `glm5_next_text`，45 层、隐藏维度 4096，实际量化类型为 `W8A8_MXFP8`。两次启动均加载 79/79 个分片，记录可用 KV 缓存 65.18 GiB。共约 622 秒，`DAILY_STATUS=passed`，`SERVICE_EXIT=0`。

| 证据 | 实测结果 |
|---|---|
| `image-id.txt` | 成品镜像 `sha256:8ff03a60b2dd8fc2b9c9aaef7420989be504313ff563d626a02df830537c2991` |
| `output/mooncake-result.json` | FAKE 插件 `0.1.0rc4`，SHA-256 `2312f8b693b417cab8f6e2dcd793a5265e9ab74401d994a078df6357d9c5f892`，KV Client `9ab97778d52d349bc8d257a4ab346fe7ebd91959`，Store `80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c` |
| `output/write/test-report.json` | 4/4，无缓存错误，生成新 FAKE 对象，有连接器证据，回答正确 |
| `output/readback/test-report.json` | 5/5，无缓存错误，读到本轮对象，外部命中，有连接器证据，回答正确 |

归档位于 `/home/tc03-a5.dzp8kxj1/reports/ucm-daily/daily.8jkuBunL/a34a45f5-8676-4666-b070-c5a8ce14d097`。上表镜像 ID 在该目录的上一级。此次首轮只覆盖该插件与独立试跑配置。后续三组联调已通过，正式定时结果以主分支记录为准。

## 在 A5 核对全部模型

执行下方命令后，五个用例各有一行结果。TC-01 和 TC-04 共用一份权重，两个引擎分别检查配置。成功时输出 `MODEL_CHECK=ready CASES=5/5 MODELS=4`。分片正在下载时可能有缺失或长度不符，其他用例仍会检查。传输完成后运行输出中的复检命令即可。预检不访问 NPU，不启动推理，不修改站点。仅检查文件结构、可读性和大小，不计算整个模型的内容摘要。

```bash
systemd-run --wait --pipe --quiet --collect --expand-environment=no -p EnvironmentFile=/etc/ucm-daily/daily.env -p UMask=0077 /bin/bash -eu -c '
cd "$(mktemp -d /home/kv-models.XXXXXXXX)"
curl -q -fLsS --cacert "$UCM_CA_BUNDLE" --proto "=https" --proto-redir "=https" --retry 3 -o check-models.pyz https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261226.1/check-models.pyz
echo "46cb0b851eb849416d32acfc0cf5f4d73d2df686421b6def6116e3cfe7f0526b  check-models.pyz" | sha256sum -c -
echo "下次复检 /usr/bin/python3 -I -B -u $PWD/check-models.pyz"
exec /usr/bin/python3 -I -B -u check-models.pyz
'
```

可用 `--model-root /home/models` 忽略已安装站点的路径，或 `--site /绝对路径/nightly.json` 指定另一份站点配置。若从源码运行，使用 `python3 scripts/daily/inspect_models.py a5`。只核对模型目录，不读取令牌。

- TC-03 使用 `GLM-5.3-Flash-w8a8-mxfp8`，参考配置的语言模型为 45 层、隐藏维度 4096，索引引用 79 个权重文件。
- TC-05 使用 `GLM-5.3-w8a8`。按[SGLang 的示例](https://github.com/sgl-project/sglang/blob/edefd0033bdd875ef2fd323084f435936147baee/docs/docs/hardware-platforms/ascend-npus/model-deployment/tutorials/glm_5_3.mdx#L68-L73)准备完整目录，保留 `rot.safetensors` 和 `optional/`。当前[普通 W8A8](https://modelscope.cn/models/Eco-Tech/GLM-5.3-w8a8)索引引用 181 个编号分片和一个旋转文件。[带 C8 的导出](https://modelscope.cn/models/Eco-Tech/GLM-5.3-w8a8c8)同样声明 `W8A8_DYNAMIC`，还含注意力层的 INT8 KV 标记。当前试跑配置只验证普通 W8A8。相邻的 C8 目录只作诊断，不会自动替代所选权重。实际文件数量以每份模型自身的索引为准。

## A5 单卡诊断与镜像选择

TC-04 早期运行 `fdc16643-a826-498b-b675-5f060db2695b` 已通过插件下载、安装和符号检查，在引擎启动阶段报 `aclrtGetMemInfo 107002`。同一台 A5、驱动 25.6.0、同一张 0 号卡，单独执行 `torch.npu.set_device(0)` 和 `torch.npu.mem_get_info(0)` 取得如下结果。

| 实测镜像 | 环境 | 不加载模型的结果 |
|---|---|---|
| TC-04 旧成品 `ddcb19c435d7` | SGLang B051、CANN 9.2.0、torch-npu 2.13.0 | 设备加载 `cann-hybm-compat.tar.gz` 时出现 `E39011`，设置设备返回 507033 |
| TC-01 成品 `c1fde765b9d7` | vLLM、CANN 9.3.0.P257、torch-npu 2.10.0.post7 | 可读取空闲量和总显存，分别为 131586052096 和 132338679808 字节 |
| SGLang P250 基础镜像 `774073ddd64d` | CANN 9.3.0.P250、950、ARM64 | 0 号卡显存可读，空闲 131585208320 字节，总量 132338679808 字节，`tc04-sg93-probe.service` 正常退出 |

可以定位到设备初始化，尚不能区分软件包签名校验、解压、安装或其他环境差异。旧镜像仅保留用于对照。不要混用不同镜像中的 CANN 文件，也不要把 TC-01 成品当作 SGLang 镜像。

TC-04 和 TC-05 共用 [SGLang 昇腾镜像](https://ascend.github.io/sglang/) 的 950 ARM64 基础环境。已按摘要核对官方仓库中六个版本的 `memfabric-hybrid` 安装层。下表显示镜像中的 HYBM 文件 SHA-256 前 12 位。

| 版本 | memfabric-hybrid | HYBM 摘要 | 现场证据 |
|---|---|---|---|
| `cann9.2.0-950-B051` | 1.5.0.dev20261119 | `bdf766b2db1b` | 与 TC-04 初始化失败样本一致 |
| `cann9.2.0-950-B091` | 1.5.0.dev20261217 | `06ea849906c4` | 未实测 |
| `cann9.3.0-950-20261216` | 1.3.1 | `58002122a796` | HYBM 与 TC-01 的样本一致，本站点未导入 |
| `cann9.3.0.P250-950-20261222.post1` | 1.5.0.dev20261220 | `7ab14e119ee4` | 单卡能读显存，基础镜像和成品均无法加载 NPU 算子 |
| `cann9.3.0.P250-950-20261222` | 1.5.0.dev20261220 | `7ab14e119ee4` | 单卡显存及算子导入通过。TC-04 图捕获时编译失败 |
| `cann9.3.0.P250-950-20261223` | 1.5.0.dev20261220 | `7ab14e119ee4` | 未实测 |
| **`cann9.3.0.P250-950-20261224`** | 1.5.0.dev20261220 | `7ab14e119ee4` | 见 [Triton 运行时编译](#triton-运行时编译) |

### 先验证 SGLang 运行环境

TC-04 的旧成品 `f06603e5ec83` 在运行 `81fb019e-168f-4b0d-8538-0fc0e9f85ec3` 时完成插件下载和安装，首次启动约 10 秒后退出。`output/write-engine.log` 中最早的异常是 `libsgl_kernel_npu.so: undefined symbol: _ZN8pybind116detail11type_casterIN2at6TensorEvE4loadENS_6handleEb`。保留原始入口、挂一张卡、无网络的基础镜像 `774073ddd64d` 直接导入算子也报相同错误。无需加载模型或启动 Mooncake 就能复现。旧成品和基于该基础镜像的其他成品仅用于对照。

| ARM64 镜像 | PyTorch 和 TorchNPU | 已核对的动态库关系 |
|---|---|---|
| `20261222.post1` | `2.13.0+cpu` 和 `2.13.0.post1+dev20261216` | `libtorch_python.so` 导出了 Tensor 转换的 `load` 和 `cast`。在所查 Torch 库中，算子库经 `libtorch_npu.so` 找不到这两个符号 |
| `20261222` | `2.15.0+cpu` 和 `2.15.0.dev20261120` | `libsgl_kernel_npu.so` 依赖 `libtorch_npu.so`，后者显式依赖 `libtorch_python.so`。两个符号都能在这条依赖链上找到 |

两个版本的 Python 包元数据都显示 `sgl-kernel-npu 2026.11.0.post4`，实际二进制不同。按[镜像依赖清单](https://ascend.github.io/sglang/)与 ARM64 清单核对完整镜像。候选的算子文件与[上游 2026.12.0.post9](https://github.com/sgl-project/sgl-kernel-npu/releases/tag/2026.12.0.post9) 中 Torch 2.15、CANN 9.3.0、950、aarch64 对应文件相同。两版 SGLang 的 21 个已核对文件一致，覆盖参数定义、Direct Linker 配置、动态加载和 Mooncake 读写。其他代码和运行时仍有差异。静态检查只能用于选型。

- 历史候选全名为 `swr.cn-southwest-2.myhuaweicloud.com/base_image/dockerhub/lmsysorg/sglang:cann9.3.0.P250-950-20261222`，SGLang 为 [1.0.2.dev595+gbed7194cd](https://github.com/sgl-project/sglang/tree/bed7194cd1e4b8c4be9f5e6b9bb005459f645af1)。
- 该历史版本的 ARM64 清单为 `sha256:82c02b6314f4d769b8a95cf521fc0f115f0877b4d70667ee78f666237ee000ad`，镜像 ID 为 `sha256:0b962524e50f0fb7df7dab530d76dd553192de3ee73bdccb1e12b425a64c540d`。如保留了上版所有镜像层，可复用约 5.83 GiB，还需约 5.62 GiB。只复用匹配摘要的层，旧成品不能直接复用。
- 先用 `--probe-device` 验证基础镜像。用原始入口初始化分配的第一张卡，读取显存后实际导入 `sglang.launch_server`、`sglang.srt.model_loader` 和 `sgl_kernel_npu`。日志在 `TRIAL_WORK/base-device-probe.log`。未启动 HTTP 服务，未加载权重。
- 成品验证用 `--image` 加完整 ID 和 `--probe-device`。通过基础镜像标签和工具、连接器检查后，在成品 Python 环境复查同样的导入。日志在 `TRIAL_WORK/device-probe.log`。两组的成品分开核对。不要通过 `TORCH_USE_RTLD_GLOBAL`、预加载其他镜像的动态库或改动测试断言来使镜像通过。
- 通过时每个模块都有一行 `DEVICE_IMPORT=ready`，新版 SGLang 还需出现 `DEVICE_TRITON=ready npu`，最后出现 `DEVICE_PROBE=ready`。缺少任何一项、显存值异常或进程非零退出时停止。本检查不证明模型推理或缓存读写通过。

### 成品镜像初始化

本轮 A5 工作目录为 `/home/tc04-a5.xm36chbt`。基础镜像 `0b962524e50f` 的 `base-device-probe.log` 显示显存可读，三个模块均已导入。成品 `sha256:056056fd6858763e1a9877f4c0681de574565e7f867a7c33365f94a41d5cd723` 沿用相同入口及 HYBM 文件。旧启动包覆盖成品的 ENTRYPOINT，`device-probe.log` 显示在 `torch.npu.set_device(0)` 内发生 `aclInit 507008` 和 `Failed to obtain the SOC version`。同一个成品使用原生入口执行 Bash 和 Python，返回 `HBM_OK (131564331008, 132338679808)`、`KERNEL_OK`。该对照未启动推理。

按 [SGLang 对应版本的说明](https://github.com/sgl-project/sglang/blob/bed7194cd1e4b8c4be9f5e6b9bb005459f645af1/docs/cookbook/autoregressive/DeepSeek/DeepSeek-V4_1.mdx#L124-L129)，该镜像的入口负责初始化 CANN 和 ATB。[A5 环境配置](../environments/a5.yaml)在 `engines.sglang` 统一指定 `base_image` 和 `launch_env.UCM_ASCEND_INIT: image`。同一引擎的新用例会自动继承。基础、成品单卡检查和业务运行都由镜像入口执行传入命令。预览中 `launchEnvSource.UCM_ASCEND_INIT` 为 `engine`，检查日志会出现 `entry=image`，用例容器启动时会出现 `ASCEND_INIT=image`。使用该模式的镜像入口需能转交传入的命令。其他环境仍可使用 `"0"` 直接运行或 `"1"` 手工加载原有工具链。

上述成品只保留作历史对照。切换基础镜像后，Mooncake 和 UCM 均需用新基础镜像各自准备成品。

### Triton 运行时编译

在 A5 独立 Script 批次 `batch.4ej0kyim` 中，运行 `202c045d-49fa-4e8f-9741-3a9733a3a933` 已使用 TP8、EP8、`ascend_ops`、`--language-model-only` 和外部缓存连接器。启动日志位于 `/home/kvclient-daily/trials/run.jkok76Ba/tc04-a5.2zlkg25y/reports/ucm-daily/daily.iUXd1WEl/202c045d-49fa-4e8f-9741-3a9733a3a933/output/write-engine.log`。第 653–655 行先报 `npu_utils.cpp` 编译失败和 ATen 要求 C++20，第 1602 行报告图捕获失败。后续 `EOFError` 出现在子进程退出时。

现场有 GCC 13.4。[Triton Ascend 3.6.0.post3 编译命令](https://github.com/triton-lang/triton-ascend/blob/v3.6.0.post3/third_party/ascend/backend/utils.py#L742-L777)在参数末尾指定 C++17。镜像内的 `utils.py:776` 与上游一致。[上游兼容性讨论](https://github.com/triton-lang/triton-ascend/issues/2637)说明了 PyTorch 2.13 和 2.14 以上版本对语言标准的不同要求。

[A5 引擎配置](../environments/a5.yaml)固定[昇腾依赖清单](https://ascend.github.io/sglang/)中 950 规格的 `cann9.3.0.P250-950-20261224`，SGLang 提交 [85f2e2f5552a](https://github.com/sgl-project/sglang/tree/85f2e2f5552ac1785e808153ae9009f10fe47f7c)。从 SWR 的 ARM64 清单和对应镜像层核对了以下内容。

| 核对项 | 结果 |
|---|---|
| ARM64 清单 | `sha256:5e773cc08df40d154ad91a36d428826f189ffa4754d05c1ee0f480a8aa081d60` |
| 基础镜像 ID | `sha256:9991f8099c5ba8a52c6f87f162e734f4c0c57ebf91cd4f4c3b111d84f0fe8315` |
| C++ 扩展 | PyTorch 2.13 的 ATen 头文件接受 C++17。Triton Ascend 仍为 3.6.0.post3 |
| 算子依赖 | TorchNPU `2.13.0.post1` 的 `libtorch_npu.so` 显式依赖 `libtorch_python.so`，后者导出了旧镜像缺失的 Tensor 转换符号。此前出错的是 `2.13.0.post1+dev20261216` |
| Ascend Ops 接口 | 镜像内 `libtorch_npu.so` 与核对用的 2.13.0.post1 Wheel 中的文件逐字节相同。按该版本算子声明静态核对 [SGLang 的两处调用](https://github.com/sgl-project/sglang/blob/85f2e2f5552ac1785e808153ae9009f10fe47f7c/python/sglang/srt/layers/moe/token_dispatcher/ascend_ops.py#L400-L520)，分发和合并的位置参数个数、可选参数名、返回值个数均匹配。跨卡结果见[首轮通过记录](#tc-04-的-a5-首轮通过记录)。 |
| 设备包 | HYBM 的 SHA-256 仍为 `7ab14e119ee4831e72849bbfd6a7342d1c2d3d39627db956c8cc75cf7f273838` |

[单卡预检](../scripts/daily/trial_device.py)根据[引擎声明](../tasks/daily/engine_adapters.py)在临时容器内使用独立缓存，调用 `driver.active.get_current_target()`。[固定版驱动](https://github.com/triton-lang/triton-ascend/blob/v3.6.0.post3/third_party/ascend/backend/driver.py#L294-L330)会构建并加载 NPU 扩展。日志需要同时出现 `DEVICE_TRITON=ready npu`、预期的模块导入记录和有效的显存值，且容器应正常退出。新建镜像先检查基础镜像，再检查成品。使用 `--image` 时核对基础镜像标签并检查成品。TC-03 的 vLLM 入口不依赖这项探测。

2026-12-26，A5 上的 `kvclient-sg-base-1224.service` 校验了全部 22 层，导入 Docker 后的完整 ID 和 `linux/arm64` 均匹配。第 16 层通过重试补齐。检测到在跑的任务，程序跳过单卡检查。本次只确认基础镜像已就绪。

保留图捕获、八卡并行配置和原有验收条件。单卡编译检查只验证运行时扩展，完整推理仍需单独验收。

### 纯文本模型加载

A5 的 `/home/tc04-a5.jf6tc4mu` 使用成品 `056056fd6858`、框架 `641bd7e3802c` 和 Script。单卡探测返回 `entry=image`、`DEVICE_PROBE=ready`，业务容器也打印了 `ASCEND_INIT=image`。Master 进入 Serving。运行 `c4db179a-5319-4c55-9646-acb7eb1c0366` 的 `output/write-engine.log` 第 339 行出现视觉编码器与 MoE A2A 不兼容的异常，其他七个进程同样失败。后续 `EOFError` 和父进程退出发生在这些异常之后。

该版本的 [SGLang 模型配置](https://github.com/sgl-project/sglang/blob/bed7194cd1e4b8c4be9f5e6b9bb005459f645af1/python/sglang/srt/configs/model_config.py#L1335-L1347)把 `--disable-multimodal` 和 `--language-model-only` 分开处理。[视觉塔构建条件](https://github.com/sgl-project/sglang/blob/bed7194cd1e4b8c4be9f5e6b9bb005459f645af1/python/sglang/srt/models/deepseek_v4.py#L5207-L5221)使用[跳过视觉塔的判断](https://github.com/sgl-project/sglang/blob/bed7194cd1e4b8c4be9f5e6b9bb005459f645af1/python/sglang/srt/runtime_context.py#L562-L574)。本组只发文本请求，因此在[模型运行配置](../environments/profiles/a5/profile.deepseek-mooncake.yaml)启用 `language_model_only`，用引擎的原生能力跳过视觉塔。其他引擎和配置不受影响。涉及图像输入时需另行确认引擎及并行方式。

SGLang [读取 V4.1 配置时](https://github.com/sgl-project/sglang/blob/bed7194cd1e4b8c4be9f5e6b9bb005459f645af1/python/sglang/srt/configs/deepseek_v41.py#L23-L66)会将 `DeepseekV41ForCausalLM` 转为 `DeepseekV4ForCausalLM`。后者在[允许纯文本加载的架构列表](https://github.com/sgl-project/sglang/blob/bed7194cd1e4b8c4be9f5e6b9bb005459f645af1/python/sglang/srt/server_args.py#L383-L397)中。保留权重原始配置即可。

[权重加载逻辑](https://github.com/sgl-project/sglang/blob/bed7194cd1e4b8c4be9f5e6b9bb005459f645af1/python/sglang/srt/models/deepseek_v4.py#L5887-L5904)也会跳过未构建的视觉塔对应的权重。无需裁剪模型文件。这组配置只覆盖文本请求。

### MoE 通信后端与镜像依赖

A5 的 Script 试跑 `batch.any1vi7x` 使用框架 `cec7ace1b795` 和成品 `056056fd6858`。运行 `09c13eac-3fcb-4da9-817b-31978451ed27` 的 `output/write-engine-argv.json` 已包含纯文本参数、DeepEP 和外部缓存连接器。插件安装通过。首次启动时，`output/write-engine.log` 第 306 行报告缺少 `deep_ep`，第 394 行确认 DeepEP 无法使用。此时尚未执行缓存写入。

[官方 V4.1 部署示例](https://github.com/sgl-project/sglang/blob/bed7194cd1e4b8c4be9f5e6b9bb005459f645af1/docs/docs/hardware-platforms/ascend-npus/model-deployment/tutorials/deepseek_v4.1_flash.mdx#L93-L115)使用 9.2 B061 镜像。此站点的 9.3 P250 环境改用 [SGLang 的 AscendOpsDispatcher](https://github.com/sgl-project/sglang/blob/bed7194cd1e4b8c4be9f5e6b9bb005459f645af1/python/sglang/srt/layers/moe/fused_moe_triton/layer.py#L248-L312)。参考[上游 A5 V4 Flash FP8 测试](https://github.com/sgl-project/sglang/blob/bed7194cd1e4b8c4be9f5e6b9bb005459f645af1/test/registered/npu/accuracy/deepseek_v4_flash/test_npu_deepseek_v4_flash_fp8_4p_gpqa_a5.py#L98-L116)，预填充使用 `allgather`，解码使用 `low_latency`。上游测试使用四卡 V4 Flash，本次通过的是八卡 V4.1 Flash。[AllGather](https://github.com/sgl-project/sglang/blob/bed7194cd1e4b8c4be9f5e6b9bb005459f645af1/python/sglang/srt/layers/moe/token_dispatcher/ascend_ops.py#L199-L207)要求 TP 与 EP 相等并均分专家。

单卡预检按配置检查通信依赖。选择 `ascend_ops` 时加载调度器并核对 `torch_npu` 的 `npu_moe_distribute_dispatch_v2` 和 `npu_moe_distribute_combine_v2`。选择 `deepep` 时检查 `deep_ep.Buffer` 和 `deep_ep.Config`。预检不执行跨卡通信。缺依赖时停止，不自动切换后端或安装软件。

复跑时核对 `output/write-engine-argv.json` 和 `output/readback-engine-argv.json`。两次启动都应带有 `--language-model-only`、`--moe-a2a-backend ascend_ops`、对应的 `--moe-ascend-ops-config` 及外部缓存连接器。仍须核对写入与重启回读的业务报告。

### 专家并行通信窗口

A5 独立试跑 `batch.fpj9x77p` 复核了 12 月 24 日镜像。成品 `sha256:540e82f841f3` 已通过单卡显存、算子及 Triton 检查。运行 `99816055-8acd-4aba-97af-367e61725e2b` 在图捕获的 MC2 分发阶段报 `561002 / EZ1008 / Get WinSize failed`。见 `output/write-engine.log` 第 674 至 676 行。

本次复用同一个成品和 `ascend_ops`。[SGLang 在创建 NPU MoE 通信组时](https://github.com/sgl-project/sglang/blob/85f2e2f5552ac1785e808153ae9009f10fe47f7c/python/sglang/srt/distributed/parallel_state.py#L133-L160)优先读取 `DEEPEP_HCCL_BUFFSIZE`，这个参数不会切换 MoE 后端。试跑在[模型配置](../environments/profiles/a5/profile.deepseek-mooncake.yaml)中将它设为 `1800`，其他组继续用 `HCCL_BUFFSIZE=256`。在本轮 `plan.json` 的 `launchEnv` 核对这两个值。[CANN 9.3 分发接口](https://gitcode.com/cann/ops-transformer/blob/9619116a388374acdaad7cf35655470cf2a7ab3c/mc2/moe_distribute_dispatch_v2/op_api/moe_distribute_dispatch_v2_base.cpp#L166-L183)将 EP 组缓冲区大小传给分发算子。[窗口检查](https://gitcode.com/cann/ops-transformer/blob/9619116a388374acdaad7cf35655470cf2a7ab3c/mc2/moe_distribute_dispatch_v2/op_host/op_tiling/moe_distribute_check_win_size.h#L462-L519)会汇总多种失败。相同成品调大 MoE 组缓冲区后通过了八卡启动与重启，1800 MB 是本站点已验证的配置，未测量最小值。

### 一次准备 TC-05 和 TC-04 的镜像

在 A5 缓存好通过单卡检查的基础镜像后，使用对应启动包逐组执行 `--prepare-image`。两组共用基础镜像，Mooncake 组另建 Store。仅构建不会映射 NPU、读取模型、启动 Master 或下载 Nightly。保留各自的 `TRIAL_IMAGE` 及日志。

使用本分支的 [批量准备脚本](../deploy/daily/prepare-trial-images.sh) 时，在已有站点代理、可信证书的终端运行 `bash deploy/daily/prepare-trial-images.sh tc05 tc04`。一组失败仍会尝试另一组。保留输出的 `IMAGE_WORK`，从其中的 `images.txt` 取各自的完整 ID。已有工具归档可通过 `TRIAL_TOOLS_ARCHIVE` 指定。

## 复用已构建的 TC-04 成品

本台 A5 已有成品，复跑时在下方完整试跑命令末行追加 `--image sha256:540e82f841f3124cd5a7aa42c2dc859ef54e82ce9a7edef8b862e201f44ee106`。其他机器首次切换基础镜像时先按下一节重新构建。旧成品 `056056fd6858` 只用于历史对照。得到新成品后可在完整试跑命令的末行追加 `--image` 和本机记录的完整 `TRIAL_IMAGE` 值，跳过构建。示例会自动省略 `--image-cache` 和 `--tools-archive`，以免和 `--image` 冲突。框架核对成品标签后仍会做一次单卡检查。TC-05 需要单独的 UCM 成品。

## A5 上从单卡检查到完整试跑

在已配置站点证书和代理的 A5 宿主机用 root 执行。完整试跑会自动检查基础镜像。单独预检为可选步骤。确认没有其他任务使用相同镜像缓存。若下载中断，重新执行可续传。不会修改站点、时钟或定时器。

```bash
systemd-run --wait --pipe --quiet --expand-environment=no -p EnvironmentFile=/etc/ucm-daily/daily.env -p UMask=0077 /bin/bash -eu -c '
if systemctl is-active --quiet kvclient-sg-base-1224.service kvclient-a5-assembly.service kvclient-a5-images.service kvclient-a5-trial.service; then echo "镜像或组装任务忙，稍后再执行"; exit 2; fi
case $(systemctl show -p ActiveState --value kvclient-daily.service) in inactive|failed) ;; *) echo "每日看护忙"; exit 2;; esac
mkdir -p /home/kvclient-daily/trials
cd "$(mktemp -d /home/kvclient-daily/trials/run.XXXXXXXX)"
echo "KIT=$PWD/run-tc04.pyz"
curl -q -fLsS --cacert "$UCM_CA_BUNDLE" --proto "=https" --proto-redir "=https" --retry 3 -o run-tc04.pyz https://github.com/xiaotangyuan528/inference-regression/releases/download/tc04-a5-20261226.1/run-tc04.pyz
echo "da6861f8eac41f956d286c39b8ab194b647c5c8102be53b7aa7a380c0d855d93  run-tc04.pyz" | sha256sum -c -
exec /usr/bin/python3 -I -B -u run-tc04.pyz --work-root "$PWD" --probe-device --image-cache /home/kvclient-image-cache
'
```

下方命令从基础镜像构建成品并执行完整的 TC-04。只有单卡和资源检查都通过才会使用八卡。已有同版工具归档可以复用。TC-05 改用末行 `' trial tc05 --model /home/models/GLM-5.3-w8a8`，先确认本机有完整权重。TC-03 可以使用 `' trial tc03`。一次只试跑一组，避开每日看护窗口。

```bash
systemd-run --collect --unit=kvclient-a5-trial --expand-environment=no -p EnvironmentFile=/etc/ucm-daily/daily.env -p UMask=0077 /bin/bash -euo pipefail -c '
case $(systemctl show -p ActiveState --value kvclient-daily.service) in inactive|failed) ;; *) echo "每日看护忙"; exit 2;; esac
if systemctl is-active --quiet kvclient-sg-base-1224.service kvclient-a5-assembly.service kvclient-a5-images.service; then echo "镜像或组装任务忙"; exit 2; fi
case "$1" in
  tc04) tag=tc04-a5-20261226.1; manifest=3c70dc447c6f21c3298b95cd1f45b316b7a4d9c7b51b338ad348b2430a5baae9 ;;
  tc03|tc05) tag=tc03-05-a5-20261226.1; manifest=78518eecb30bdfc0f613c38fd9b5508813f43f7b304b7c9a94149e30dcc355a3 ;;
  *) exit 2 ;;
esac
mkdir -p /home/kvclient-daily/trials
cd "$(mktemp -d /home/kvclient-daily/trials/run.XXXXXXXX)"
export http_proxy="${http_proxy:-${https_proxy:-}}"
base=https://github.com/xiaotangyuan528/inference-regression/releases/download/$tag
kit=run-$1.pyz
shift
for f in SHA256SUMS "$kit"; do curl -q -fLsS --cacert "$UCM_CA_BUNDLE" --proto "=https" --proto-redir "=https" --retry 3 -o "$f" "$base/$f"; done
echo "$manifest  SHA256SUMS" | sha256sum -c -
grep -F "  $kit" SHA256SUMS | sha256sum -c -
args=(--work-root "$PWD")
reuse=0
for opt in "$@"; do case "$opt" in --image|--image=*) reuse=1;; esac; done
if (( ! reuse )); then
  args+=(--image-cache /home/kvclient-image-cache)
  f=/home/tc04-a5.p2yat2m9/tools.tar
  if test -s "$f" && echo "a275d40ded5ff1ab916a68bc73137affa4188c38731e282b2ffed89db080ea01  $f" | sha256sum -c -; then args+=(--tools-archive "$f"); fi
fi
exec /usr/bin/python3 -I -B -u "$kit" "${args[@]}" "$@"
' trial tc04 --model /home/models/DeepSeek-V4.1-Flash/deepseek-ai/DeepSeek-V4___1-Flash
```

```bash
journalctl -u kvclient-a5-trial.service -n 40 -f -o cat
```

按 Ctrl+C 只退出日志查看。以 `TRIAL_WORK` 区分各次运行。记录本次 `TRIAL_IMAGE`，复验时使用下节的 `--image` 方式。

试跑退出后，在同一台 A5 上用以下命令核对最近一次 TC-04 的归档。若最近一次启动的是另一组，请直接按本轮 `TRIAL_WORK` 指定目录。核对 `status=verified`、`caseStatus=passed`、两项证据列表都含 TC-04、`serviceExitCode=0`。独立试跑不核对正式定时服务。

```bash
(
set -eu
d=$(journalctl -u kvclient-a5-trial.service -o cat --no-pager | sed -n 's/^TRIAL_WORK=//p' | tail -1)
[[ "$d" =~ ^/home/kvclient-daily/trials/run\.[A-Za-z0-9]+/tc04-a5\.[a-z0-9_]+$ ]] || { echo "最近一轮没有 TC-04 工作目录"; exit 2; }
echo "$d"
python3 -IB "$d/app/daily.py" report --verify --archive "$d/reports/ucm-daily"
)
```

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
- `--probe-device` 按需下载并导入基础镜像，或通过 `--image` 核验已有成品。只用首张指定卡。SGLang 还会检查实际模块加载和冷缓存下的 Triton 运行时编译。不读模型，不构建 Store，不启动 Master。日志以 `DEVICE_PROBE=start` 中的路径为准。
- `--prepare-image` 不读权重、不分配 NPU。缺少基础镜像时按 ARM64 摘要获取，镜像层中断可指向同一个 `--image-cache` 目录续传。缓存目录应由本人独占，避免并发写入。工具层首次构建还需下载工具归档，已有同版归档可传 `--tools-archive`。Mooncake 需要构建机能访问 Ubuntu 软件源和 GitHub，包括 pybind11 子模块。
- 保存输出中的完整 `TRIAL_IMAGE=sha256:...`。同一套 SGLang 基础镜像下，TC-04 成品含额外的 Mooncake Store，TC-05 使用单独成品。不要将基础镜像 ID 或 TC-02 的专用镜像传给其他用例。

```bash
read -r -p '粘贴 TRIAL_IMAGE 等号后的完整 ID ' image
python3 -u run-tc04.pyz --image "$image" --check &&
python3 -u run-tc04.pyz --image "$image"
```

在线 `--check` 及完整试跑会自动执行单卡检查。新建 SGLang 成品时，构建前检查基础镜像，构建后检查成品。复用已有成品时只检查成品。任一检查失败即停止，不启动模型或 Master。`--check` 还可能构建镜像、启动临时 Master、检查设备和制品，预检不执行推理。资源有余量时可以直接运行 `python3 -u run-tc04.pyz --image-cache /home/kvclient-image-cache`。每次调用创建独立的 `TRIAL_WORK`，不覆盖 `/etc/ucm-daily`、系统服务或已有定时器。试跑期间避免与定时任务竞争设备。不要同时试跑多组。

## 显存和启动风险

1. vLLM 按总显存设置利用率上限。SGLang 950 的静态预算按可用显存估算，若最少空闲量低于最多空闲量的 90%，在预检阶段提示。两种方式均按最紧张的卡计算并默认预留 8 GiB。预算和设备快照会进入复核，启动时的通信和临时分配仍可能导致显存不足。
2. TC-03 对照 [GLM-5.3-Flash W8A8_MXFP8](https://www.modelscope.cn/models/Eco-Tech/GLM-5.3-Flash-w8a8-mxfp8) 的嵌套模型配置和量化描述核对。使用原生 A5 引擎，未启用 MiniMax 专用补丁。
3. TC-04 的注意力 DP8 和 EP8 复用同一组 8 卡。[SGLang 的 A5 参考部署](https://docs.sglang.io/docs/hardware-platforms/ascend-npus/model-deployment/tutorials/deepseek_v4.1_flash)示例用 DeepSeek-V4.1-Flash-1017 和 B061。本站点沿用已验证过结构的 DeepSeek FP8，尚未确认与该快照逐文件一致。相同权重在 vLLM 通过检查，并不代表 SGLang 的模型加载或 Mooncake 预取已通过。
4. TC-05 参考 [GLM-5.3 W8A8](https://www.modelscope.cn/models/Eco-Tech/GLM-5.3-w8a8) 的 182 个分片，约 711.57 GiB，八卡均分约 89 GiB。按静态预算上限 0.85 估算，每卡至少需约 105 GiB 可用显存才能通过预算检查。[SGLang 参考部署](https://github.com/sgl-project/sglang/blob/edefd0033bdd875ef2fd323084f435936147baee/docs/docs/hardware-platforms/ascend-npus/model-deployment/tutorials/glm_5_3.mdx#L129-L160) 使用 TP16。本组按单机 TP8 试验，权重分配不均、通信和 KV 缓存还会增加实际开销。

## 验收和记录

从 `BATCH_REPORT` 进入批次报告，按 `DAILY_RUN` 和 `RUN_ID` 找到本轮目录。核对下载、安装、首次启动、写入、重启、回读均成功。两次最终答案均需符合参考答案，必须在重启后实际读取本轮 FAKE 新文件，并且无相关读写错误。保留 `output/write` 和 `output/readback` 的业务报告、原始证据及两阶段引擎日志。

| 组别 | 必查证据 |
|---|---|
| TC-03 | 至少两个不同层的保存、提交成功、外部前缀命中增量和逐层加载。提交按层号与键数匹配前序保存记录，每条记录只使用一次。按本次请求对应的 AscendStore 日志核验请求字节数与返回字节数。 |
| TC-04 | Direct Linker 有真实的 `batch_set_v2` 调用，每个池的逐键写入结果完整且全部成功，预取完成并读到本轮 FAKE 文件。空任务和卸载统计数均不足以通过。 |
| TC-05 | 两次启动的 `*-argv.json` 和 `*-ucm.yaml` 都匹配本轮缓存路径。检查集中卸载和 8 个 rank 各 78 层加载完成。提交或等待失败时保留 `direct-io-error`，后续成功也不能抵消。 |

只有两阶段业务报告、运行及批次复核全部成功后，再记录用例 ID、运行 ID、模型路径与版本、镜像 ID、引擎及插件或 Wheel 版本和摘要。复用同一成品镜像复跑后再更新站点指派。共享联调不用于 RC 放行。

## 目前验证到哪一步

在隔离的 Linux x86_64 环境使用公开启动包、Git bundle、[Mooncake 插件 0.1.0rc4](https://github.com/xiaotangyuan528/Mooncake/releases/tag/kvclient-mooncake-0.1.0rc4)和 [A5 Nightly 20261224002](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51493390931)进行离线回归。systemd、Docker、设备、模型推理、时钟响应和 Store 读写均使用替身。旧版 `20261222` 的基础与成品镜像已有 A5 单卡对照。新版 `20261224` 的 TC-04 现场结果见[首轮通过记录](#tc-04-的-a5-首轮通过记录)。

| 范围 | 离线结果 |
|---|---|
| 三组试跑的 40 个场景 | 每组验证计划、权重预检、设备探测成功、注入 E39011、准备镜像、复用镜像预检和完整六步 Script。另为两组 SGLang 各注入基础镜像缺符号、显存正常但缺少导入证据、成品缺符号和成品出现 `aclInit 507008`，均未启动 Master 或模型。TC-04 还从新建镜像走完六步，两次设备探测都执行。模拟缺少 MoE 合并算子时在加载模型前停止。两组 SGLang 分别验证基础镜像的 ATen 编译失败、缺少 Triton 成功证据，以及新建和复用成品时的编译失败，均未进入模型启动。 |
| 公开附件和批量构建 | 两组都成功、TC-04 下载失败、TC-05 下载失败三种情形均只登记成功的镜像。 |
| 本页的 A5 命令 | 检查每日看护忙、下载占用、启动包校验失败和单卡探测。复用现有成品时只做一次设备检查，未调用构建。新建镜像时检查基础镜像和成品。模拟站点证书只读挂载，TC-04 和 TC-05 各自完成六步，均未修改站点。 |
| 通信窗口试跑版 | 用公开启动包离线模拟首次构建与成品复用，核对 Docker 收到的两个缓冲区值。复用镜像后 `report --verify` 返回 `verified`，模拟的 TC-04 功能和资源证据均可复核。 |
| 全量回归 | 通信窗口试跑版通过 529 项 Python、17 项 Node 测试。Script 本地回环完成 11 步。DSH 本地回环分别完成 7 次和 12 次决策。 |

### 适配接口复核

| 用例 | 离线核对内容 |
|---|---|
| TC-03 | 从原生镜像提取 [vLLM-Ascend 分层读写和日志方法](https://github.com/vllm-project/vllm-ascend/blob/c09d3e20b9c45c80b34ae3781440d90904a44023/vllm_ascend/distributed/kv_transfer/kv_pool/ascend_store/kv_transfer.py)。正常写入及回读两种接受，读写各自的少传字节、负值、缺日志与保存提交失败共七种拒绝。 |
| TC-04 | TC-04 的独立试跑包在离线模拟的 SGLang 进程入口两次均收到 `HCCL_BUFFSIZE=256` 和 `DEEPEP_HCCL_BUFFSIZE=1800`。另按 12 月 24 日镜像锁定的 [SGLang `85f2e2f` 加载器](https://github.com/sgl-project/sglang/blob/85f2e2f5552ac1785e808153ae9009f10fe47f7c/python/sglang/srt/mem_cache/unified_cache/linker_factory.py)和 [Mooncake 队列](https://github.com/sgl-project/sglang/blob/85f2e2f5552ac1785e808153ae9009f10fe47f7c/python/sglang/srt/mem_cache/storage/mooncake_store/mooncake_direct_linker.py)模拟存储返回值。空任务没有计入写入，多键写入失败、结果缺失和空结果均记录错误。预期 176 字节时仅完整回读通过，175 字节和空结果均被拒绝。 |
| TC-05 | 用早期 950 镜像的动态加载器及 24 日 Wheel 中的 `UcmDirectLinker` 和 `UcmDirectStoreAdapter` 校验配置、提交、等待。模拟 8 个 rank 各 1 次批量卸载、78 层加载，总计 632 条完成事件。等待抛错和空任务均未追加成功记录。8 次等待异常均有失败证据。 |

### TC-03、TC-04 的 Mooncake 构建与插件复核

| 检查项 | 离线结果 |
|---|---|
| 镜像打包路径 | 按[构建脚本](../docker/mooncake/build-store.sh)的选项，在固定 Store 提交、pybind11 子模块和 yalantinglibs 源码上生成 Linux ARM64 目标，再运行 `ninja -n mooncake_master store engine`。脚本复制的 8 个二进制文件均有生成目标，另 3 个 Python 文件均存在。使用交叉配置和替代的 CANN、系统依赖，未执行编译和链接。 |
| 插件接口 | 校验 rc4 归档摘要 `2312f8b693b417cab8f6e2dcd793a5265e9ab74401d994a078df6357d9c5f892`。按[固定头文件](https://github.com/nrj868/Mooncake/blob/80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c/mooncake-store/include/storage/external/external_store_plugin.h)核对 ARM64 插件入口和 11 个回调指针。TC-04 已通过插件符号检查和读写验证。 |
| 与 A5 已通过版本的关系 | rc4 插件和[TC-02 的 rc13 Wheel](tc02-a5-trial.md)均取自 KV Client 提交 `9ab97778`。两个包中 `libkv_client.so`、`libkv_metrics.so`、`libkv_transport.so` 的 `.text` 逐库一致，22 个 ACL 依赖相同，均使用 `aclrtHostRegister`。仅 metrics 库整文件相同。两组 Mooncake 均已分别验证初始化。 |
| 镜像依赖 | vLLM-Ascend 的 Mooncake 插件已通过 TC-03 首轮业务检查。旧 SGLang 成品 `056056fd6858` 在保留入口时已导入算子，但在图捕获时失败。成品 `540e82f841f3` 已通过插件加载、写入和重启回读。 |

TC-03 已完成 A5 实机读写和三组联调。TC-04 已完成 A5 首轮独立试跑和归档核验，尚未加入每日计划。TC-05 还需要核对成品和全流程。启动包不改每日清单，DSH 真网关不在本次验收范围内。

源码入口为 [打包](../scripts/daily/package_trial.py)、[单组入口](../scripts/daily/manual_trial.py)、[Mooncake 环境](../scripts/daily/trial_mooncake.py)、[引擎适配](../tasks/daily/engine_adapters.py)、[证据复核](../scripts/daily/case_evidence.py)。回归覆盖[用例与证据](../tests/test_a5_trials.py)、[单卡检查](../tests/test_a5_trial_device.py)和[镜像及临时服务](../tests/test_a5_trial_support.py)。
