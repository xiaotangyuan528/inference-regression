# A2 单机验证 GLM 推理与 Mooncake 外部回读

这项诊断用于判断问题发生在模型启动、推理回答还是缓存链路。正式每日看护仍由 Docker＋DSH 调度，依次下载候选包、安装、启动、写入、重启和回读。诊断报告单独保存，不计入五组每日结果或 RC 门禁。

## 在 A2 宿主机运行

从仓库根目录执行 `python3 scripts/build-a2-model-probe.py` 可以生成 `runs/a2-model-probe.pyz`。将这个文件复制到已分配的 Linux ARM64 宿主机，进入文件所在目录。宿主机需有 Python 3.8 或更高版本、Docker、驱动和 `npu-smi`。工具使用本机权重，镜像缺失时按固定摘要拉取。

**只检查权重**。运行 `python3 a2-model-probe.pyz`。这一步无需卡，不启动容器。工具优先使用显式传入的 `--model` 目录。自动查找常用路径时须有且仅有一份匹配的模型。

**单独验证模型**。如果模型已在 `/mnt/model/GLM-5.2-w4a8c8`，可直接运行下列命令。

```bash
python3 a2-model-probe.pyz --run
```

**带配套运行包验证外部回读**。有同事提供且来源可信的已解压目录时，可以直接运行下列命令。此模式会执行运行包里的代码，无需先跑上面的单独验证。路径按实际位置填写。

```bash
python3 a2-model-probe.pyz --run --bundle "$HOME/kvclient-glm52-real/glm52-runtime-abi-matched"
```

- 运行包应包含 `kvclient-commit.txt`、`mooncake-commit.txt`、可执行的 `kv_ns_size_tool` 和 `mooncake_master`、`python/mooncake` 及其配套动态库。KV Client 限定为复测版本 `86dc70ae1d1460e11d6b1449b4213ff28622f8cc`，Mooncake 的提交号以包内文件为准。两份提交号用于追溯，不能证明二进制来源。
- 引擎镜像为 `quay.io/ascend/vllm-ascend:v0.30.0` 的 ARM64 版本。工具核对镜像 ID 和平台，默认禁用模型在线下载。用例目录、模型和运行包分别挂载，只有本轮证据目录可写。引擎和 Master 采用本机回环地址和动态端口。
- 启动前和获取每日任务的物理卡锁后均检查空闲情况。GLM-5.2 使用 0–7 号卡，要求各卡无进程、健康且报告至少 57,000 MB 空闲 HBM。与每日任务共用 `UCM_DAILY_ARCHIVE`，如有自定义路径须保持一致。退出只停止带本轮唯一标签的容器。
- 默认尝试从唯一默认路由解析业务网卡。多网卡主机可同时指定本机 `HCCL_IF_IP` 和 `GLOO_SOCKET_IFNAME`。默认等待引擎就绪 3,600 秒，可用 `--timeout` 调整。

## 如何看结果

终端输出 `PROBE_DIR`。查看该目录下的 `probe.json`、`engine.log` 和请求、响应文件。带运行包时，另有 `reference/layout.log`、`reference/master.log`、配置和本轮 FAKE 文件。

| 结果 | 判定依据 |
|---|---|
| `checkpoint_checked` | 核对模型类型、层数、量化描述、索引、分片头与文件长度。检查范围不含全部权重数据的逐字节校验。 |
| `MODEL_ONLY=passed` | 本轮服务就绪，模型 ID 与本轮一致。固定账单的甲、乙、丙及合计分别为 3120、2000、2100、7220 元。检查 JSON 中的整数值，允许键顺序、空格和推理文本不同。 |
| `GLM52_LOCAL_RESET=passed` | 在上述回答检查基础上，两次请求分别答对。首次请求产生符合布局的 FAKE 对象，清空本机前缀缓存返回成功，第二次请求读取了本轮新对象，同时出现本次请求的 `PR23_WIRE get` 日志。 |
| `failed` | 回答与参考值不符，退出码 1。 |
| `incomplete` | 缺少条件或证据，退出码 2。先看 `phase` 和 `error`。如果运行包不含逐笔观测代码，普通服务日志不能替代读取证据。 |

本次复现采用带足够长公共前缀的账单题。相比原记录的短文本续写，增加了参考答案校验，因此对象数和读写次数可能变化。同事记录的 7 个对象和 693 笔写、5,544 笔读用于说明当时的覆盖情况，不能作为其他请求的固定门槛。复现工具也不代替原归档的逐笔摘要审计。

## 配置与适用范围

| 配置 | 权重与资源 | 使用范围 |
|---|---|---|
| `glm52`，默认 | GLM-5.2 W4A8C8，78 层，TP8、专家并行、PP1 | 同事已有 A2 单机实测。可单独验证模型或提供配套运行包。 |
| `flash4` | GLM-5.3-Flash W4A8，TP4、专家并行，0–3 号卡 | 同事记录了单机 TP4 的批量模式。这里仅试跑推理，需传入实际的 ModelSlim 权重目录并核对机器规格。 |
| `flash8` | GLM-5.3-Flash W8A8，TP8、专家并行，0–7 号卡 | 单机可行性实验。[vLLM-Ascend v0.30.0 指南](https://docs.vllm.ai/projects/ascend/en/v0.30.0/tutorials/models/GLM5.3-Flash.html#glm53-flash-5-2-a2)给出的是两台 A2 的部署方式。 |

```bash
python3 a2-model-probe.pyz --profile flash4 --model /mnt/model/GLM-5.3-Flash-w4a8 --run
```

GLM-5.2 按同事的低并发配置启动。上下文 4,096，单批最多 1,024 token，最多 2 条序列，启用 eager，显存利用率 0.91。主 KV 使用 INT8，Indexer 使用 BF16，Block 为 128 token。配套运行包内的 KV Client 使用相同布局，`kv_ns_size_tool` 必须输出 `tenant-a:7237632`。这个字节数只适用于此版本与配置。

实测每卡可见 60.96 GiB，按 91% 分配约 55.47 GiB。每卡权重约 46.89 GiB，激活约 0.25 GiB，其他开销约 0.49 GiB，引擎报告的 KV Cache 约 7.85 GiB。各项已四舍五入。换模型或权重版本时应检查占用最高的那张卡，不能仅按总文件大小除以卡数来推算。

现场记录提到 95 个权重分片。另查 [GLM-5.2 W4A8C8 公开权重](https://www.modelscope.cn/models/Eco-Tech/GLM-5.2-w4a8c8/files)时，发现索引除了 95 个编号分片还引用了 `rot.safetensors`。工具以当前目录里的索引为准。

正式任务加载[独立 Mooncake 插件](https://github.com/nrj868/Mooncake/blob/80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c/mooncake-store/src/client_external_store.cpp#L14-L32)，同事的参考包使用已编入的 KV Client 后端。复现成功后仍需用当轮候选插件做引擎重启回读。两种诊断均记录 `engineRestarted=false` 和 `dailyAcceptance=false`。

[KV Client 模型规格](https://github.com/ModelEngine-Group/unified-cache-management/blob/5e724b99cc4bdfeafbc208b05eea5b5c44465150/kv_semantics/docs/zh/guide/kv-client-user-guide.md#L339-L358)要求 vLLM 下 GLM-5.3-Flash 使用 bulk。规格声明不构成端到端运行证据。原 TC-03 要求逐层，保留该判据，不能用 Flash 的 bulk 结果或 GLM-5.2 的回读结果替代。
