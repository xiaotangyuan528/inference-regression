# TC-01 · DeepSeek-V4.1-Flash 缓存写入与重启回读

vLLM-Ascend → UCM → KV Client → FAKE。缓存方式为非逐层（整 Block）。

本组默认停用。对照 [DeepSeek 模型配置](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash/raw/main/config.json)，文字部分 `text_config` 为 `deepseek_v41_text`，40 层、隐藏维度 5120。勿将视觉编码器的层数作为文字层数。[vLLM-Ascend 的部署示例](https://docs.vllm.ai/projects/ascend/zh-cn/v0.34.0rc/tutorials/models/DeepSeek-V4.1-Flash.html)有明确的硬件与量化条件，不据此认定 A2 单机八卡可运行。

## A5 单机准备

**先单独试跑。** 每日清单仍只启用 TC-02。新环境的模型启动、缓存写入、重启回读和业务答案都需要在 A5 实机确认。

| 条件 | 试跑行为 |
|---|---|
| 模型 | 默认检查 `/home/models/DeepSeek-V4.1-Flash/` 的模型配置、分词器、权重索引及每个分片。外层文件不全时查找两级子目录，跳过软链接。若发现多份完整权重，使用 `--model` 指定唯一目录。只读挂载到 `/models/daily`。 |
| 镜像 | [A5 配置](../../../environments/profiles/a5/profile.deepseek-v41-dp8.yaml)锁定 `quay.io/ascend/vllm-ascend:v0.34.0rc1-a5` 的 ARM64 摘要和 ID。缺失时按摘要拉取，主机需能访问 Quay。核对驱动与 CANN 9.3.0 的兼容性。使用 [plain 工具层](../../../scripts/build-daily-image.sh)，不添加 MiniMax 补丁。已安装 TC-02 的镜像不会被替换。 |
| 资源 | 8 张 950 系列卡，TP1、DP8、专家并行、V2、Block 128。共享试跑按最忙卡计算统一预算，每卡预留 8 GiB，配置上限 90%。Engram 表卸载到 CPU，由 DP 共享，需给主机预留足够内存。`--shm-size 512g` 是共享内存上限。 |
| 运行 | 参考 [vLLM-Ascend 950PR 和 950DT 指南](https://docs.vllm.ai/projects/ascend/en/v0.34.0rc/tutorials/models/DeepSeek-V4.1-Flash.html)和[同版 UCM 单机示例](https://github.com/ModelEngine-Group/unified-cache-management/blob/eb325cc539097468a2382c3ffca08f1f578a740c/docs/docs-site/docs/en/user-guide/model-tour/vllm/deepseek/index.md#L2124-L2244)。使用单机内部负载均衡、回环接口、短文本和 eager 模式。关闭本地前缀缓存，保留 UCM 外部缓存。 |
| 缓存 | `use_layerwise: false`。按[同版 ASU 示例](https://github.com/ModelEngine-Group/unified-cache-management/blob/eb325cc539097468a2382c3ffca08f1f578a740c/examples/ucm_config_asu.yaml#L26-L34)分别给 FA、WA 设置字符串命名空间。使用 KV Client FAKE，保留重启前的数据。 |

## 独立试跑

下载[试跑包 20261223.1](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc01-a5-20261223.1)并按发布说明核对 SHA-256。宿主机需要 Python 3.9 及以上、Git、Docker、昇腾驱动和 `npu-smi`。已有固定基础镜像时直接运行最后一行。终端可联网但 Docker 拉取超时时，先用本分支的 [trial_image.py](../../../scripts/daily/trial_image.py) 导入同一镜像。将两个文件放到当前目录，已下载过部分镜像时把 `--cache` 换成原有缓存目录。

```bash
python3 -I -u trial_image.py --cache /home/tc01-image-cache --image sha256:271d905bf78e47dcc75affbb742b5b504d163709620ed52981b53e3972839e6e --source quay.io/ascend/vllm-ascend@sha256:8daf572a9862165f7bc8b0978098bf8bbd0138b4dad57cf81fee872d0d8bdc11
python3 -u run-tc01.pyz --model /home/models/DeepSeek-V4.1-Flash/deepseek-ai/DeepSeek-V4___1-Flash
```

- `--plan` 只预览编排和用例，不访问网络、Docker 或 NPU。`--check` 准备镜像并做环境与当日包预检，不启动推理。默认直接运行用例，每次都创建新目录。
- `--work-root` 可指定已有的工作盘父目录，默认 `/home`。已有本次生成的成品镜像时，传入 `--image sha256:完整镜像ID` 复用。`TRIAL_IMAGE` 对应本机 Docker 镜像库中的 `kvclient-daily:trial-…`，用 `docker image ls --no-trunc kvclient-daily` 查看。首次构建复用 [ARM64 工具归档](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261223.1)中的 Node、DSH、wrapt，支持用 `--tools-archive` 指定相同归档。只提取工具并核对摘要。

已发布的 `20261223.1` 入口没有 `--image-cache` 参数，需要自行指定完整的模型目录。分支源码另支持自动查找模型目录和通过 `--image-cache` 续传。

- 现场若只有外层 `config.json`，内层为 `deepseek-ai/DeepSeek-V4___1-Flash` 和指向它的软链接，默认命令会选中内层。也可以直接指定 `--model /home/models/DeepSeek-V4.1-Flash/deepseek-ai/DeepSeek-V4___1-Flash`。
- 若已用 curl 下载了一部分，传入原有 `image-cache` 目录。同一缓存目录请勿并行写入。缓存目录由本人管理，父目录需存在。缺少本地基础镜像时，直接使用终端网络下载同一固定镜像。复跑指定同一目录可复用已核对的层并尝试续传。请预留约 9.3 GiB 下载空间以及 Docker 解包和构建空间。
- 中断后保留文件名为 `摘要.part` 的断点，连接重置等临时错误最多尝试 12 轮。若代理拒绝 Range 请求，保留断点并退出。遇到小层 `curl 63` 时用更新后的脚本和原缓存重试。脚本为跳转响应预留至少 64 KiB 的传输上限，最终仍按清单逐层核对精确字节数和 SHA-256。
- 优先使用系统证书或 `UCM_CA_BUNDLE`。仅在未指定 CA 且 curl 返回 60 时，对固定摘要的公开镜像文件重试，限定 HTTPS，下载后逐层核对 SHA-256。导入不改旧标签、Docker 代理或服务。启动前仍要验证固定镜像 ID、系统及架构。

用例执行与验收

- 使用北京时间当天最新有效的 A5 Nightly。当天没有包、证书例外下没有匹配的独立摘要、包身份或附件不匹配时停止。不会自动改用 A2 或历史 RC。
- 入口依次调用 `nightly.py`、Docker 宿主机入口、容器内 Workflow。模式为 `script`，不使用真实 DSH 网关。镜像自检使用本地模拟响应。不安装系统服务、不通知、不发布、不改每日清单。

## 通过条件与排查

1. 确认本轮只启用 TC-01，核对 Wheel 的目标、源码提交及摘要。下载、安装、首次启动、写入、重启、回读均需成功。
2. **写入 5/5**。执行[固定问答](../../common/datasets/workshop.json)。回答正确，无缓存错误，整块保存回调与 FAKE 配置有效，创建新对象，写入字节增加。
3. **回读 6/6**。保留 FAKE 数据重启引擎，再发相同请求。回答正确，无缓存错误，整块加载回调与 FAKE 配置有效，外部命中 token 和加载字节均增加，实际读取了本轮写入的对象。
4. 两次启动的 TP、DP、量化、缓存模式与命名空间一致，批次为 `DAILY_STATUS=passed` 且 `SERVICE_EXIT=0`。仅有 HTTP 200、预检成功或 DSH 工具自检通过都不足以判定功能通过。

命令输出的 `TRIAL_WORK` 指向本轮独立目录。查看其中的 `plan.json` 和 `reports/ucm-daily/batch.*/summary.json`。使用输出的 `DAILY_RUN` 和 `RUN_ID` 定位本轮 `output/`，查看 `write-engine.log`、`readback-engine.log`、对应的 `*-argv.json`、`*-ucm.yaml` 以及 `write/test-report.json`、`readback/test-report.json`。

本轮只验证 A5 上的 TC-01。通过后再单独验证 MiniMax 的权重、算子和逐层缓存。
