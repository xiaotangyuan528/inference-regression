# A5 混合制品与用例隔离验收

本页复现独立联调的 TC-02 → TC-01 → TC-03。另见[正式站点](a5-ucm-daily.md#正式四用例站点)，正式顺序为 TC-01 → TC-02 → TC-03 → TC-04。

使用[独立试跑包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/a5-assembly-20261226.1)和[包内指派](../config/trials/a5-assembly.json)。代码提交为 `e9e34b66a1231c5748b68c5edbe4a1ab7998274e`。现有正式站点仍在北京时间 03:00 执行 TC-02 → TC-01。独立试跑不会升级 `/opt/inference-regression`、修改 `/etc/ucm-daily`、调整主机时钟或改变正式排期。

| 顺序 | 模型 | 引擎与连接器 | 取包要求 | 写入和回读检查 |
|---|---|---|---|---|
| TC-02 | MiniMax-M2.7 W8A8 | vLLM-Ascend、UCM | 当天 A5 Nightly Wheel | 4 + 6 |
| TC-01 | DeepSeek-V4.1-Flash | vLLM-Ascend、UCM | 与 TC-02 版本和文件摘要相同 | 5 + 6 |
| TC-03 | GLM-5.3-Flash W8A8 MXFP8 | vLLM-Ascend、Mooncake | 固定插件 0.1.0rc4，独立 Master | 4 + 5 |

三组都使用 FAKE。每组单独创建容器，挂载固定镜像对应的权重与本组制品。按同一组的写入数据做重启回读。运行 `scripts/daily/manual_batch.py` 和 `nightly.py`，经 `scripts/run-a2-docker-daily.sh` 执行相同的 Workflow。Script 顺序执行，不需要 DSH 网关。DSH 的回环证据见[评审记录](daily-assembly-review.md)，本包仅验收 Script。

## 2026-12-26 三组同批通过

A5 上的 `kvclient-a5-assembly.service` 使用 [`e9e34b6`](https://github.com/xiaotangyuan528/inference-regression/commit/e9e34b66a1231c5748b68c5edbe4a1ab7998274e) 运行 Script。批次报告为 `/home/kvclient-daily/2026-12-26/trial-102734-1jx4wzzv/summary.json`。三组均返回 0，`DAILY_STATUS=passed`、`SERVICE_EXIT=0`。`TRIAL_REVIEW` 返回 `status=verified` 和 `caseStatus=passed`，`functionalEvidence` 与 `resourcesReleased` 均包含三组。此次为共享试跑，通知关闭、未补包，未参与 RC。正式 03:00 排期仍为 TC-02 → TC-01。

| 用例 | 运行 ID | 本批制品 | 上一组退出后需复查的卡 | 复查范围内的最低空闲显存变化 | 复查次数和耗时 |
|---|---|---|---|---|---|
| TC-02 | `f0ddee8a-e0f0-4d0e-9803-6a3255556eb1` | A5 Nightly Wheel | 首组 | 不适用 | 不适用 |
| TC-01 | `a617ad7a-f6b6-472d-91a1-e3a0b5b1e1de` | 同一份 Wheel | 0–6 | 17,831 → 125,530 MB | 1 次，1.414 秒 |
| TC-03 | `da97830f-bf33-47aa-86ed-d1b02a83f6fd` | Mooncake 插件 | 0–7 | 11,662 → 125,609 MB | 5 次，16.630 秒 |

两次交接均由 `HBM_HANDOFF=waiting` 转为 `ready`。表中为框架实际复查耗时，包含采样和间隔。两次均在 60 秒上限内完成。本批验证了按需等待，未验证锁冲突或进程异常退出。

| 制品 | 版本 | 源码提交 | SHA-256 |
|---|---|---|---|
| Wheel | `0.1.0.dev20261226001+develop.a5` | `c9875b04e8d1577b44735e5eeb0f39d7b0b76a0b` | `753c8b855c0b3913a414a1be8deb82e470b8c404b3f512bc58908df6a4210764` |
| Mooncake | `0.1.0rc4` | `9ab97778d52d349bc8d257a4ab346fe7ebd91959` | `2312f8b693b417cab8f6e2dcd793a5265e9ab74401d994a078df6357d9c5f892` |

TC-03 复用了[试跑指派](../config/trials/a5-assembly.json)中的首轮成品镜像 `sha256:8ff03a60b2dd8fc2b9c9aaef7420989be504313ff563d626a02df830537c2991`。重启时加载 79/79 个分片，报告可用 KV 缓存 65.18 GiB。首次启动 340.398 秒，写入 60.470 秒，重启 199.389 秒，回读 12.406 秒。回读日志在 `/home/kvclient-daily/2026-12-26/trial-102734-1jx4wzzv/TC-03/work/daily.17nmnQCh/da97830f-bf33-47aa-86ed-d1b02a83f6fd/output/readback-engine.log`。

## 在 A5 上启动

以 root 在已安装的 A5 宿主机执行。请在共享八卡可用、远离正式批次的时间段运行。正式服务正在执行时命令会退出。此包复用本地三份成品镜像、模型、站点代理、证书与只读取包凭据。不会构建镜像或补触发 Nightly。临时服务名固定，正在运行时重复提交会被 systemd 拒绝。

```bash
systemd-run --collect --expand-environment=no --unit=kvclient-a5-assembly -p EnvironmentFile=/etc/ucm-daily/daily.env -p UMask=0077 /bin/bash -euo pipefail -c '
case $(systemctl show -p ActiveState --value kvclient-daily.service) in inactive|failed) ;; *) echo "正式看护忙，未启动试跑"; exit 2;; esac
root=${UCM_DOCKER_WORK_ROOT:-/home/kvclient-daily}
[[ "$root" == /* && "$root" != / && "$(realpath -m -- "$root/packages")" == "$root/packages" ]]
mkdir -p -- "$root/packages"
cd "$(mktemp -d "$root/packages/accept.XXXXXXXX")"
curl -q -fLsS --cacert "$UCM_CA_BUNDLE" --proto "=https" --proto-redir "=https" --retry 3 -o run-a5-assembly.pyz https://github.com/xiaotangyuan528/inference-regression/releases/download/a5-assembly-20261226.1/run-a5-assembly.pyz
echo "af41799c498e8e041060d21f5491300ba9e13b6eeaba95d983a431c835696f3c  run-a5-assembly.pyz" | sha256sum -c -
echo "KIT=$PWD/run-a5-assembly.pyz"
exec /usr/bin/python3 -I -B -u run-a5-assembly.pyz --run
'
```

看到 `Running as unit` 表示任务已经交给 systemd。断开终端后仍会执行。用下面的命令查看进度。按 Ctrl+C 只退出查看。

```bash
journalctl -u kvclient-a5-assembly.service -n 50 -f -o cat
```

只想看静态计划时，将启动命令末行的 `--run` 改成 `--plan`。要检查模型、镜像、设备和取包元数据，可改成 `--check`。这两种操作均不会启动模型。预览日期受主机时钟影响，执行和预检会用受信 HTTPS 返回的 GitHub 时间核对北京时间日期。

## 如何验收

运行结束后，提取最近一次提交的关键日志。查看日志不需要凭据。

```bash
journalctl -u kvclient-a5-assembly.service --no-pager -o cat | awk '
/^Started / {s=""}
/^(KIT=|TRIAL_FRAMEWORK=|TRIAL_CASES=|BATCH_REPORT=|TRIAL_NIGHTLY_DATE=|DAILY_MODE=|NIGHTLY_API=|NIGHTLY=|Verified |Running TC-|HBM_HANDOFF=|  - TC-|RUN_ID=|\[TC-0[123]\] 各步骤耗时|批次未完成|DAILY_STATUS=|TRIAL_REVIEW=|正式看护忙|kvclient-a5-assembly.service:|run-a5-assembly.pyz:)/ {s=s $0 ORS}
END {printf "%s",s}'
```

1. 核对 `TRIAL_FRAMEWORK`、`TRIAL_CASES` 和 `DAILY_MODE=script`。预期实际执行三组，每组有自己的运行 ID。
2. 必须同时看到 `DAILY_STATUS=passed`、`SERVICE_EXIT=0`、`TRIAL_REVIEW.status=verified` 和 `caseStatus=passed`。单独的 `verified` 只说明证据匹配，失败批次也可以存有完整证据。
3. 在 `TRIAL_REVIEW.runs` 中，TC-02 和 TC-01 的 `artifact` 为 `wheel`，版本、源码及文件摘要一致。TC-03 为 `mooncake`，版本 `0.1.0rc4`，文件摘要 `2312f8b693b417cab8f6e2dcd793a5265e9ab74401d994a078df6357d9c5f892`，Store 提交 `80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c`。不同制品的源码可以不同。
4. `functionalEvidence` 和 `resourcesReleased` 均包含全部三组，`trial=true`、`resourcePolicy=shared`、`notification=disabled`、`rc=not-applicable`。这是共享联调，正式定时接入和 RC 放行需另行确认。

### 连续复用同一组卡时看什么

旧版 `34c1d0d` 曾在 TC-01 容器退出、显存尚未恢复时中断 TC-03。复验应保留三组原顺序。新版会比较上组退出时各卡的可用显存和下组的需求。已满足要求时直接继续，无需等待日志。需要复查时查看 `HBM_HANDOFF`。

| 日志 | 含义 |
|---|---|
| `waiting` | 列出本次复查的空闲卡和最低可用显存，立即采样，此后最多每两秒检查一次。 |
| `ready` | 需要复查的卡已达到计划目标。继续计算实际显存预算，并执行完整预检。 |
| `busy` | 尚未恢复的卡上出现进程，结束等待，按共享规则检查可用资源。 |
| `timeout` | 60 秒复查窗口用尽。按最新预算和预检结果判断是否允许执行。若仍不足，对应组为 `preflight/incomplete`。 |

原始退出快照保存在上一组的 `release`。本组的 `hbmHandoff` 提供复查次数、实际用时和末次读数。若没有 `runId`，先看这一组的 `phase` 和 `error`。仅预检时的 `resources` 可能早于上一组运行。三组都通过后再决定是否接入正式看护。

报告保存在 `BATCH_REPORT` 指向的 `summary.json`。例如 `/home/kvclient-daily/2026-12-26/trial-140000-abcdefgh/` 中有三个用例目录。各组的 `report.json` 记录自己的阶段和制品，`work/daily.*/<runId>/output` 存放原始证据。使用独立归档盘时，以日志中的实际路径为准。试跑启动包支持在动作后增加 `--work-root /data/kvclient-daily` 指定完整工作目录。正式站点的配置方法见[工作目录](daily-harness-design.md#制品组装与用例隔离方案)。

如果当天 Wheel 还未发布，手动试跑不会等包、退回昨天或触发补包，TC-03 仍可运行。若插件、模型或一组容器出错，查看对应组的 `phase` 和 `error`。健康组可继续，整批保留失败。定时看护的等包和补触发策略只作用于已明确启用该能力的正式 A5 定时批次。

重查证据时，使用启动日志中的 `KIT` 全路径和汇总 JSON 中的 `batch` 字段。运行 `/usr/bin/python3 -I -B "$KIT" --report "$BATCH"` 前需将这两个变量设为本轮值。若工作目录不同，还需指定本次试跑相同的 `--work-root`。复核不重新执行推理。
