# 每日看护的北京时间排期

## A5 现有站点每天北京时间 09:40

[正式四用例站点](a5-ucm-daily.md#正式四用例站点)沿用 `kvclient-beijing-clock.service`。先用 `systemctl show kvclient-beijing-clock.service -p ActiveState -p StatusText` 查看排期。若服务已是 `active` 且显示 `Beijing 09:40 target`，无需重新应用。

### 从 12 月 26 日版的 03:00 切换

仅适用于已安装补偿服务的 A5。确认看护和联调空闲后，用 root 执行。下列命令从[已安装的框架](tc02-download.md#更新已有站点)生成一份与[仓库调度脚本](../deploy/daily/beijing_schedule.py)摘要一致的副本，用它调用 `apply-a5`。直接用 12 月 26 日版安装目录中的旧脚本执行 `apply-a5` 会切回 03:00。

```bash
(
set -euo pipefail
umask 077
mkdir -p /home/kvclient-daily/packages
cd "$(mktemp -d /home/kvclient-daily/packages/clock.XXXXXXXX)"
sed 's/^A5_TIME = "03:00"$/A5_TIME = "09:40"/' /opt/inference-regression/deploy/daily/beijing_schedule.py > beijing_schedule.py
echo 'af9a4a802216e1202f229d9095c1efb1570f81a7a090fbb137727eec18e3873c  beijing_schedule.py' | sha256sum -c -
/usr/bin/python3 -IBu "$PWD/beijing_schedule.py" apply-a5
)
```

保留 `CLOCK_BACKUP`，核对 `BEIJING_TIMER=waiting Beijing 09:40 target` 和下次日期。此操作只重启补偿服务，保留整机时间、原有账号和用例顺序。09:40 的调度登记单独写入 `last-dispatch-0940`。到点后查[当批结果](a5-ucm-daily.md#查看当前进度)和[账号认证](nightly-wheel.md#验证最近一批是否用了站点令牌)。

### 网络依赖

调度服务和看护服务启动时各自从 `/etc/ucm-daily/daily.env` 读取代理。SSH 终端里的 `export` 不会更新这些服务。若代理由另一台电脑直接提供，那台电脑和代理端口必须保持可用。若通过 SSH 反向转发访问，还需保持对应的 SSH 连接。仅校准主机时间不会停用已安装的补偿服务。切回原生日历前要核对时段，当前模板为 03:00。

## 新装或尚未启用的站点

先下载 [beijing_schedule.py](../deploy/daily/beijing_schedule.py) 并校验文件摘要。在 Linux 宿主机上使用系统 Python 3.9 或更高版本。新机器先预览，再安装框架。已有 Nightly 站点直接预览，保留当前框架、镜像和权重。

## 第一步　只看时间和排期

```bash
/usr/bin/python3 -I -B beijing_schedule.py plan
```

省略 `plan` 效果相同。预览不启用定时器，不修改系统时间、时区、NTP 或站点文件，不占用 NPU。装过框架的站点用 root 运行，脚本通过临时进程读取站点已有的代理和 CA。非默认安装目录加 `--root /实际安装目录`。新站点可在终端设置 `https_proxy` 和 `UCM_CA_BUNDLE`，后者指向可信 CA 文件。无法验证 GitHub HTTPS 响应时先检查网络及证书。

| 预览字段 | 如何判断 |
| --- | --- |
| 已加载的日历或倒计时 | 结合 `active`、`inactive` 判断是否正在等待。旧的 120 秒配置留在磁盘上并不代表即将触发。 |
| 北京时间、主机偏差、主机预计显示 | 比较绝对时间，显示时区不同不会产生假偏差。主机时区为上海且快 28,796 秒时，北京时间 03:00 对应机器约 10:59:56。 |
| `BUSINESS_DATE` | 预期执行日。原服务使用启动时的主机时间换算北京时间选包。若触发时日期可能不同，脚本停止，保留原设置。 |
| `PLAN=native` | 偏差在 120 秒以内。启用时沿用框架原有的北京时间 03:00 定时器及其备份、校验逻辑。 |
| `PLAN=compensated` | 偏差较大。启用后由独立服务计算相对等待时间，不把主机 11 点或固定日期写进配置。 |
| `PREINSTALL=ready` 或 `CHECK_ONLY` | 仅做了安装前时间预览或已安装站点的检查。都不代表已排期。 |

## 第二步　安装后显式启用

新机按 [A5 部署说明](a5-ucm-daily.md)安装 Nightly 站点，再运行一次 `plan`。已有站点无需重装。核对执行顺序、取包日和已有任务后运行以下命令。

```bash
/usr/bin/python3 -I -B beijing_schedule.py enable
/usr/bin/python3 -I -B beijing_schedule.py status
```

原日历模式显示 `NIGHTLY_TIMER=waiting`。补偿模式显示 `BEIJING_TIMER=waiting`，由 `kvclient-beijing-clock.service` 开机自动恢复等待。两种方式只选一种。补偿模式下原 `kvclient-daily.timer` 在平时为 `inactive disabled`，请勿再手动启用它。

- 补偿服务每小时通过可信 HTTPS 复核时间，到点前再核对业务日期、原服务、临时试跑和已有排期。每个目标时段只在开始后的 5 分钟内尝试触发一次。新站点默认 03:00，已过时段时从次日开始。开机太晚或持续断网会错过当天任务。
- 到点后短暂增加 `/run/systemd/system/kvclient-daily.timer.d/99-kvclient-beijing.conf`，清空旧触发条件，启动原定时器。定时器空闲后仅清理本脚本的临时文件。未知覆盖配置、已运行的任务及原有的 120 秒文件都会保留。定时选项的重置方式见 [systemd.timer](https://man7.org/linux/man-pages/man5/systemd.timer.5.html)。
- 程序及调度记录保存在 `/var/lib/kvclient-beijing-clock/`。调用 systemd 前先登记日期，避免响应丢失后重复触发。登记只表示已尝试。若 systemd 接收请求失败，请核对日志后决定是否手动补跑。
- 原服务继续执行站点自己的顺序、模式和 Nightly 策略。A5 双用例站点以 Script 顺序执行 TC-02、TC-01，同批共用一个 Wheel。当天缺包仍按原策略等待，超时记为未完成。

## 第三步　查看结果或停用

```bash
journalctl -u kvclient-beijing-clock.service -n 20 --no-pager -o cat
journalctl -u kvclient-daily.service -n 150 --no-pager -o cat | grep -E 'BATCH_REPORT=|NIGHTLY=|Running TC-|RUN_ID=|DAILY_STATUS=|批次未完成'
```

补偿日志的 `DISPATCHED` 只表示定时器已启动。请核对同一批次的制品、全部启用用例的执行结果及 `DAILY_STATUS=passed`。主机时钟偏差仍会反映在日志时间上。

暂停补偿模式用 `/usr/bin/python3 -I -B beijing_schedule.py disable`，不终止推理。暂停原日历模式用 `systemctl disable --now kvclient-daily.timer`。主机校准后，补偿服务会继续按北京时间计算。若要切回原日历，等本轮结束后先停用补偿服务，再依次执行 `plan`、`enable`。
