# TC-02 在 A2 上的下载和验收

[打开本版下载页](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261217.2) · [框架代码](https://github.com/xiaotangyuan528/inference-regression/tree/tc02-a2-20261217.2) · [候选 Wheel 列表](https://github.com/xiaotangyuan528/unified-cache-management/releases)

**这次只验收 TC-02。** 在 A2 上用固定 Docker 镜像和 DSH，验证 MiniMax-M2.7 FP8 通过 vLLM-Ascend、UCM Connector、KV Client 逐层写入 FAKE，重启引擎后回读。其他四组保持关闭。

## 1. 从 GitHub 下载

**方法一，浏览器下载。** 下载 [tc02-a2.tar](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.2/tc02-a2.tar) 和 [tc02-a2.tar.sha256](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.2/tc02-a2.tar.sha256)，将两个文件放到 A2 的同一个空目录。在该目录以 root 执行下面一行。GitHub 自动生成的 Source code 压缩包缺少离线工具。

```bash
sha256sum -c tc02-a2.tar.sha256 && tar -xf tc02-a2.tar && bash tc02-a2/install-tc02.sh
```

**方法二，A2 能直接下载时。** 在空目录执行下面一行。脚本会新建独立目录，下载并校验上述两个文件，然后调用同一个安装入口。只想取文件时，在末尾加 ` --download-only`。

```bash
curl -q -fLsS --proto '=https' --proto-redir '=https' -o download-tc02.sh https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261217.2/download-tc02.sh && bash download-tc02.sh
```

首次下载若遇到证书错误，使用站点提供的可信 CA。curl 可通过 `CURL_CA_BUNDLE` 指定文件，下载脚本也支持 `UCM_CA_BUNDLE`。部署时按提示输入 CA 绝对路径，定时服务会按该配置访问 GitHub。

## 2. 在服务器完成首次配置

| 准备项 | 在哪里准备 |
|---|---|
| 主机环境 | Linux ARM64、systemd、Docker、Git、/usr/bin/python3 3.10+、npu-smi、已分配的 8 张 910B3。Git 只从包内的 framework.bundle 创建本地副本。 |
| 镜像与模型 | 使用已经在这台机器跑通过 FP8 推理的 vLLM-Ascend 基础镜像和 MiniMax-M2.7 FP8 权重目录。两者均留在服务器上。 |
| 运行依赖 | 包中已带宿主机 PyYAML 6.0.3、ARM64 Node.js 24.22.3、DSH 0.2.2-rc.1 和 wrapt 1.17.2。安装器从本地基础镜像制作固定镜像，记录完整镜像 ID。 |
| 服务与通知 | 仅在服务器填写 DSH 的 `/v1/messages` 地址、模型名和 Key，以及小鲁班接收人和 Token。配置保存在 `/etc/ucm-daily/daily.env`，权限 0600。 |
| 每日取包 | 宿主机需允许 HTTPS 读取 `api.github.com`、`github.com` 和 Release 下载重定向域名。DSH 容器要能访问模型服务，宿主机要能访问小鲁班。 |

安装位置为 `/opt/inference-regression`。如发现已有不同版本或未提交的改动，安装器会停止并保留原目录。首次安装会进行预检，不会自动启用定时器或发送演练通知。

**只有下载权限就够用。** 每批从官方 develop 获取一次源码提交，在 UCM Fork 选择对应候选并核对下载摘要。绿区默认关闭出包和发布权限。若出现 `release-build-required`，请在蓝区生成匹配的新候选，再执行 `bash /opt/inference-regression/deploy/daily/tc02.sh check`。框架无需为新 Wheel 重装。若服务器仅能接收人工搬运的文件，安装包仍可用，但定时服务必须能在线选包才能完成验收。

本版由[套件清单](https://github.com/xiaotangyuan528/inference-regression/blob/tc02-a2-20261217.2/testcases/kvclient/suite.yaml)选择用例。首次安装只启用 TC-02。预览站点执行计划时使用下面的命令，确认 `enabledCases` 只有 TC-02，`errors` 为空。

```bash
cd /opt/inference-regression
python3 scripts/daily/nightly.py /etc/ucm-daily/nightly.json --plan
```

如已有旧版代码和站点配置，先在停机窗口保留旧目录与站点备份，核对新目录和配置后再切换。旧版 `cases` 仍按原清单执行，切换方式见[启用范围和异常处理](https://github.com/xiaotangyuan528/inference-regression/blob/tc02-a2-20261217.2/docs/nightly.md#启用范围和异常处理)。

## 3. 启动定时验收

预检通过、确认资源可用后，在 A2 执行以下命令。第一步仅在演练进程中去掉模型 Key，并发送一条异常通知。演练符合预期后，启用宿主机本地时间每天 01:00 的正式服务。

```bash
cd /opt/inference-regression
bash deploy/daily/tc02.sh drill && systemctl enable --now kvclient-daily.timer
systemctl list-timers kvclient-daily.timer
```

正式服务由 `nightly.py` 选包并准备固定镜像，Docker 内由 DSH 按步骤选择动作。框架检查两次回答、KV Client 逐层读写、重启后外部命中和本轮 FAKE 数据读取，归档后通知。缺少 DSH 或必要证据时按未完成处理。

## 4. 核对结果

等正式定时批次结束后，先查看验收报告。手动运行不能代替定时触发证据。

```bash
bash /opt/inference-regression/deploy/daily/tc02.sh report
```

在 WeLink 实际收到异常和成功两条通知后，将下面两个示例替换成消息中各自报告路径中的批次目录名。保留 `batch.` 前缀。

```bash
bash /opt/inference-regression/deploy/daily/tc02.sh report --received batch.异常批次 batch.成功批次
```

以 `tc02-acceptance.json` 为准。部署成功、预检通过和单次推理成功均不能单独证明整条流水线已通过。更多细节见[正式部署说明](https://github.com/xiaotangyuan528/inference-regression/blob/tc02-a2-20261217.2/docs/nightly.md)。
