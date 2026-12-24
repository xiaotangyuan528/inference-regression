# A5 独立试跑记录 · TC-01

2026 年 12 月 24 日，DeepSeek-V4.1-Flash 在 A5 上通过整 Block 写入与重启回读。写入 5 项、回读 6 项全部通过。两次回答均通过参考答案检查，重启后读到了本轮创建的 FAKE 对象。

## 两轮实测对照

| 运行 ID | 写入 | 回读 | 六步耗时合计 | 结论 |
|---|---:|---:|---:|---|
| `3867c88b-b5ba-4b75-b5bf-2e5d9b37e4a6` | 5/5 | 6/6 | 1118.338 秒 | 通过 |
| `694023aa-9a8f-4515-8902-e46dcc073d11` | 5/5 | 6/6 | 1071.112 秒 | 通过 |

已核对两轮 Script 的成品镜像 ID、Wheel 版本和 SHA-256 以及两份断言报告。两轮均为独立功能试跑。第二轮首次启动 482.690 秒、重启 428.723 秒。下方表格记录首轮数据。接入[双用例每日看护](a5-ucm-daily.md)后，仍须在同一个批次中核对两个用例的报告。

## 运行与制品

| 项目 | 本次取值 |
|---|---|
| 运行 ID | `3867c88b-b5ba-4b75-b5bf-2e5d9b37e4a6` |
| 环境 | A5 950PR 八卡共享、Linux ARM64、Script。模型权重 475.25 GiB，只读挂载 |
| 推理配置 | [A5 配置](https://github.com/xiaotangyuan528/inference-regression/blob/0f04d2bd6add0363a4c0d1cdd9349c20fc2d4efe/environments/profiles/a5/profile.deepseek-v41-dp8.yaml)使用 vLLM-Ascend 0.34.0rc1-a5、TP1、DP8、专家并行、Block 128。关闭本地前缀缓存 |
| 缓存链路 | [TC-01](https://github.com/xiaotangyuan528/inference-regression/blob/0f04d2bd6add0363a4c0d1cdd9349c20fc2d4efe/testcases/kvclient/TC-01/case.yaml) · vLLM-Ascend → UCM Connector → KV Client → FAKE，`use_layerwise=false` |
| 独立入口 | [run-tc01.pyz](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc01-a5-20261223.1)，框架提交 `0f04d2bd6add0363a4c0d1cdd9349c20fc2d4efe` |
| A5 Nightly | [构建 51493390931](https://github.com/xiaotangyuan528/unified-cache-management/actions/runs/51493390931) · [当日第 2 版](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-nightly%2Fa5-develop-20261224-2) · `0.1.0.dev20261224002+develop.a5` |
| 官方源码提交 | `ca0eb894b6d6f44443b7661b1f44bb6b3901465a` |
| Wheel SHA-256 | `5296e44e748ec782b1bbdfb19959bbaa9d2d5e08760bed69c7235c4d95923c66` |
| 基础镜像 ID | `sha256:271d905bf78e47dcc75affbb742b5b504d163709620ed52981b53e3972839e6e` |
| **成品镜像 ID** | `sha256:c1fde765b9d7a9e8fd80caa0e3e48cb2344edd8120e14d233f85224e3158133e`。现场 `docker image inspect` 与 `TRIAL_IMAGE` 一致，架构为 `linux/arm64` |

[TC-02 的系统服务](tc02-a5-nightly.md#现场验证记录)使用相同的 Wheel 和独立的 MiniMax 镜像。两组分批运行，TC-01 由手动入口调用 `nightly.py`，经过 Docker 宿主入口和容器内工作流顺序执行。镜像自检的 DSH 记录仅覆盖模拟响应。本次未启用通知，未接入定时任务，不用于 RC 放行。

## 通过依据

| 阶段 | 现场报告 | 断言及结果 |
|---|---|---|
| 写入 | `output/write/test-report.json` · 5/5 | 回答正确，无缓存错误，整 Block 保存及 FAKE 配置证据齐全，创建了新对象，写入字节增加 |
| 重启回读 | `output/readback/test-report.json` · 6/6，`writeStep=write` | 回答正确，无缓存错误，整 Block 加载及 FAKE 配置证据齐全，外部命中和加载字节增加，读到写入阶段创建的对象 |
| 结束 | 真实用例运行 ID 和批次状态 | 六步均成功，`DAILY_STATUS=passed NOTIFICATION=disabled SERVICE_EXIT=0` |

[本次版本的指标映射](https://github.com/xiaotangyuan528/inference-regression/blob/0f04d2bd6add0363a4c0d1cdd9349c20fc2d4efe/tasks/daily/connector_adapters.py)分别要求写入字节、命中 token 和加载字节增量大于零。[报告检查](https://github.com/xiaotangyuan528/inference-regression/blob/0f04d2bd6add0363a4c0d1cdd9349c20fc2d4efe/scripts/daily/report_checks.py)核对请求一致、回读对象非空且属于对应写入。现场提供的是通过状态和断言报告，未提供原始计数器增量，不能由此计算命中率。

| 取包交接 | 安装 | 首次启动 | 写入 | 重启 | 回读 | 六步合计 |
|---:|---:|---:|---:|---:|---:|---:|
| 0.306 秒 | 7.329 秒 | 528.701 秒 | 91.855 秒 | 431.726 秒 | 58.421 秒 | 1118.338 秒 |

首次启动和重启合计 960.427 秒，约占六步耗时的 86%。这些时间不含首次构建镜像和批次选包、下载。单次功能联调的耗时不能作为性能基准。

## 复用成品镜像

以下命令用于原 A5 宿主机。先将[试跑包](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc01-a5-20261223.1/run-tc01.pyz)放到当前目录，沿用已有的站点证书和网络配置。模型路径指向实际包含权重分片与分词器的目录。命令会启动一次真实推理，执行前确认八卡资源可用。

```bash
systemd-run --wait --pipe --quiet -p EnvironmentFile=/etc/ucm-daily/daily.env /bin/bash -eu -c '
pkg=$1
echo "25586d832d421bdc8cd0883dc21639b79dc1d1def38849cf6e8c3b18486130d6  $pkg" | sha256sum -c -
if [ -n "${UCM_CA_BUNDLE:-}" ]; then
  export SSL_CERT_FILE="$UCM_CA_BUNDLE" CURL_CA_BUNDLE="$UCM_CA_BUNDLE"
fi
exec /usr/bin/python3 -u "$pkg" --image sha256:c1fde765b9d7a9e8fd80caa0e3e48cb2344edd8120e14d233f85224e3158133e --model /home/models/DeepSeek-V4.1-Flash/deepseek-ai/DeepSeek-V4___1-Flash
' tc01 "$PWD/run-tc01.pyz"
```

`--image` 固定本机成品镜像，跳过镜像构建。Wheel 仍由 Nightly 按运行当日选择，需复核 `NIGHTLY` 与 `Verified`。主机时钟偏差可能影响跨日选包。新一轮单独保留运行 ID、镜像 ID、Wheel 摘要和两份报告。若换主机，需先准备相同的镜像和权重。本地镜像 ID 不提供远程下载能力。
