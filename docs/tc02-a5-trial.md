# TC-02 在 A5 上的手动联调记录

2026-12-22 · [总体设计](daily-harness-design.md) · [用例与断言](../testcases/kvclient/TC-02/README.md) · [A5 环境配置](../environments/a5.yaml)

**A5 已用原始 KV Client 源码构建的 rc13 跑通 TC-02。** 取包、安装、首次启动、写入、重启、回读均成功。写入 4/4，回读 6/6，整批约 438 秒。A5 运行的是脚本模式、共享八卡，通知关闭。尚未验证安装后的定时触发、DSH、通知送达或正式发布。

## 2026-12-22　系统服务和默认编译选项

- 现场日志已出现 `{"TC-02": 0}`、`DAILY_STATUS=passed NOTIFICATION=disabled SERVICE_EXIT=0` 和 `kvclient-daily.service: Deactivated successfully`。这证明系统服务调用成功。摘要没有运行 ID、实际安装的 Wheel 或定时触发记录，需按[服务核对步骤](tc02-download.md#站点验收与恢复)补证。
- [rc15](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50953216194) 和 [rc16](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50956003950) 均使用了明确记录的补构建。对 Fork 的直接调度返回 HTTP 422，GitHub 指明该仓库 Actions 被禁用。不能从标签存在推断出包任务正常运行。直接触发恢复后仍需要一次真实主路径验证。
- [独立出包脚本](https://github.com/xiaotangyuan528/unified-cache-management/commit/ff5988e3926da9a19cf25f8ce3437bd8525e273e) 从 rc16 起不再外部指定 `ASCEND_SUPPORTS_REGISTER_PIN`，使用新的构建目录和 `kv_semantics` 的默认值。检查实际入包的共享库引用 `aclrtHostRegister`，不依赖 `aclrtHostRegisterV2`。保留符号和依赖检查，防止构建环境变化悄悄改变产物。此结论只适用于已核对的产物。
- [rc16](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc16) 对应上游提交 `7c9da9bf6fa0b5ae01edb306c5cd82697a486ac2`。部署包记录清单摘要 `be30d098b762e0793ec3cfedc8dafb43bcb072a5b9e1814fd0d10bc0636f9a77`。Wheel SHA-256 为 `e4d34bc62858c6fb8fa424c97446b02ac97f2a6587de5d53ab2694111117738b`。单次复验使用 `python3 daily.py replay 0.1.0rc16 --case TC-02`，对照 rc13 写入 4 项、回读 6 项断言。

### 已安装站点一次复验

适用于已部署版本 20261221.3、保留本机模型、镜像、脚本模式和下载设置的 A5 站点。用 root 在服务空闲时执行。以下命令只更新框架和试跑一次，不改每日选包或启动定时器，复验不发送通知。

```bash
(
  set -eu
  cd "$(mktemp -d)"
  base=https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261222.1
  curl -q -fsSL --proto '=https' --proto-redir '=https' --retry 2 -o update-tc02.pyz "$base/update-tc02.pyz"
  echo '665de09726fe783b18ba3a4a239655c37dbb172ca402a609e44c8f093550a154  update-tc02.pyz' | sha256sum -c -
  /usr/bin/python3 update-tc02.pyz
  cd /opt/inference-regression
  /usr/bin/python3 daily.py replay 0.1.0rc16 --case TC-02
  /usr/bin/python3 daily.py report --verify
)
```

输出需包含本轮 `runs.TC-02.version=0.1.0rc16`、`caseStatus=passed`、`status=verified`，且功能证据、资源释放列表均包含 TC-02。保留本轮运行 ID 和 `BATCH_REPORT`，复查两份业务报告。执行期间可在另一终端用 `python3 /opt/inference-regression/daily.py logs --case TC-02 -f` 查看进度。单次复验使用临时服务，不用于判定每日服务是否由定时器触发。

首次安装用 [install.py](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261222.1/install.py)，SHA-256 为 `2c65543920331881f4a1902c76298123f57ecf7254fa114a2186d4bf7fcc3d82`。参见[首次安装及跟随最新候选的步骤](tc02-download.md)。

### 社区 PR 准备范围

基于 [rc16 的官方源码](https://github.com/ModelEngine-Group/unified-cache-management/tree/7c9da9bf6fa0b5ae01edb306c5cd82697a486ac2)核对后，个人 Fork 的候选构建只需移植以下三个新增文件。已在临时索引执行 `git apply --cached --check --whitespace=error`。未向社区提交 PR。

| 文件 | 评审重点 |
|---|---|
| [kvclient-ascend-candidate.yml](https://github.com/xiaotangyuan528/unified-cache-management/blob/ff5988e3926da9a19cf25f8ce3437bd8525e273e/.github/workflows/kvclient-ascend-candidate.yml) | 候选标签、构建提交和官方源码提交一致，构建只读，仅预发布任务有写权限。Fork 模板的 `SDK_SHA` 由蓝区出包端在打标签前写入。移交前与社区确认标签权限和源码选择规则 |
| [Dockerfile.ascend](https://github.com/xiaotangyuan528/unified-cache-management/blob/ff5988e3926da9a19cf25f8ce3437bd8525e273e/.github/kvclient/Dockerfile.ascend) | 构建镜像及依赖、ARM64 和 Python ABI、只导出候选及校验材料 |
| [build_ascend.py](https://github.com/xiaotangyuan528/unified-cache-management/blob/ff5988e3926da9a19cf25f8ce3437bd8525e273e/.github/kvclient/build_ascend.py) | 从同一源码构建两部分，在独立目录编译 KV Client，检查入包库和适配层的符号是否相容 |

[根目录 CMake](https://github.com/ModelEngine-Group/unified-cache-management/blob/7c9da9bf6fa0b5ae01edb306c5cd82697a486ac2/CMakeLists.txt#L21)默认打开注册优化。[KV Client 子目录](https://github.com/ModelEngine-Group/unified-cache-management/blob/7c9da9bf6fa0b5ae01edb306c5cd82697a486ac2/kv_semantics/src/common/runtime/ascend/CMakeLists.txt#L13-L15)仅在选项成立时定义宏，[源码](https://github.com/ModelEngine-Group/unified-cache-management/blob/7c9da9bf6fa0b5ae01edb306c5cd82697a486ac2/kv_semantics/src/common/runtime/ascend/ascend_buffer.cc#L74-L86)据此选择注册接口。单独编译需用干净目录。验证时分别对照普通 UCM Wheel 与候选 Wheel，保留原有 UCM 工作流、头文件和基础构建参数。框架仓的补构建、站点参数和 A5 环境适配留在本仓。

## 2026-12-21 晚间复盘

### 先区分四份构建

| 版本 | 构建差异 | 可以下的结论 |
|---|---|---|
| rc10 / rc11 | 沿用根构建的主机内存注册开关。两个包的传输库都引用 V2 接口 | rc10 在现场走到注册失败。rc11 检查了二进制，未把它计作一次相同的现场失败 |
| [诊断版 0.0.0rc121](https://github.com/xiaotangyuan528/unified-cache-management/commit/c40cdcfcc528cf5b9d751676171c3e21102a5b9e) | 在诊断分支修改了 KV Client C++，将锁页缓冲区的 V2 参数改成只做映射 | `91dd0b38-260d-4bd6-8d8e-306770fae5b4` 通过。该修改未作为正式出包前提 |
| [0.1.0rc13](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc13) | 保留 rc11 对应的 UCM 内容，从同一个上游提交单独编译 KV Client，使用普通主机注册接口 | 本页第八轮实机通过。安装器的 `--pin-tested-wheel` 与本版手动脚本默认使用此版本 |
| [0.1.0rc14](https://github.com/xiaotangyuan528/unified-cache-management/releases/tag/kvclient-ascend-0.1.0rc14) | 去掉对 rc11 基础包的依赖，从新的一份官方源码构建 UCM 基础 Wheel 和独立 KV Client 库，最后生成一个候选 Wheel | ARM64 构建、制品检查、下载和按提交选包通过。还没有 rc14 的 A5 业务报告 |

### 第八轮的原始证据索引

- 运行 ID `c1bcca7f-82b0-4987-97f8-5b4ec9a0f878`。定位到宿主机归档 `daily.KLMJL9Qr/<运行 ID>/output/`。使用上轮工作目录、固定镜像与脚本入口，显式指定 `--case TC-02 --shared --version 0.1.0rc13`。这轮没有重新执行新安装器。
- Ascend 950PR、TP8、MiniMax-M2.7-w8a8-QuaRot、vLLM-Ascend 0.30.0、UCM Connector、KV Client、FAKE 逐层缓存。取包 0.178 秒、安装 8.241 秒、首次启动 202.522 秒、写入 22.116 秒、重启 183.533 秒、回读 17.730 秒。整批耗时还包括编排与清理。
- `write/test-report.json` 确认回答正确、KV Client 写入、逐层写入、无相关错误。`readback/test-report.json` 确认回答正确、外部命中、KV Client 加载、逐层等待完成、实际读取本轮对象、无相关错误。两个报告的 `failed` 都为 0。终态 `DAILY_STATUS=passed NOTIFICATION=disabled SERVICE_EXIT=0`。
- `wheel-result.json` 记录源码 [9ab97778](https://github.com/ModelEngine-Group/unified-cache-management/commit/9ab97778d52d349bc8d257a4ab346fe7ebd91959) 和文件 `uc_manager_kvclient_fake-0.1.0rc13-cp312-cp312-linux_aarch64.whl`。Wheel SHA-256 为 `88e9d800cf06be4258808b8c54ac5c0abc1d2f2d647bcf36a1d9cd1f2763e7fa`。清单 SHA-256 为 `3e095871f4089b182eebcd7d2eec927ddc67435beae69682d60eedfb79223fdf`。二者用途不同，站点固定的是清单摘要。

### 框架、环境与证据采集

| 现象 | 判断与处理 | 验证及修复位置 |
|---|---|---|
| 下载报 `curl (60)`，随后在 `FETCH_HEAD` 后无输出 | 前者是站点证书问题，后者是大归档静默下载。长期使用可信 CA，联调才允许公开下载例外，并且逐级核对入口、归档、清单和包 | [安装器](../install.py) 和 [手动入口](../deploy/daily/manual-tc02.sh) 提示下载并校验 |
| `batch.zedn7p73` 被全局 TLS 开关阻断 | 拦截符合安全策略。只读固定版本进程会移除继承的 `GIT_SSL_NO_VERIFY`、`HARNESS_ALLOW_INSECURE_TLS`，不改宿主机设置。普通自动构建仍拒绝全局例外 | [主控](../scripts/daily/nightly.py) 和 [回归测试](../tests/test_installed_replay.py) |
| 950PR 八卡健康、显存全部误报 | 设备表多一列，进程表缺少旧格式的 Chip 列。解析兼容两类表，信息不完整仍停止 | [设备解析](../scripts/daily/ascend_devices.py) 已通过现场预检 |
| 一张卡有进程或每卡预算要求 111412 MiB | 独占拦截符合设计。获准共享后仍受整卡 85% 限制。改为按分配卡中最低空闲量计算，默认预留 8 GiB，保留用例下限和启动前复查 | [预算计算](../scripts/daily/trial_budget.py) 对 76658 MiB 快照给出 67584 MiB，启动前至少 75776 MiB。共享不等于预占显存 |
| WeightNZ 缺少算子配置，`EZ1013` | vLLM-Ascend W8A8 融合路径与现场算子不匹配。只在 A5 关闭该融合 | [A5 参数](../environments/profiles/a5/profile.minimax-w8a8-tp8.yaml)，后续运行已越过该错误 |
| `EZ0026`，`clamp_limit=0` | MC2 路径受阻。A5 关闭专家并行，保留 TP8，A2 和 A3 不继承此改动 | [参数修复](https://github.com/xiaotangyuan528/inference-regression/commit/3d560ac22f6a9cb1723ebb5da5354eba6c6d2e0b)，未验证 EP 性能 |
| Triton 编译 `sigmoid` 拒绝 BF16 输入 | 在 A5 派生镜像中对适用版本采用上游 FP32 局部转换，核对补丁前后文件哈希 | [镜像修复](https://github.com/xiaotangyuan528/inference-regression/commit/08c7573bc0dfaa0f37d894c0e472a4d92bc83c8d) 保留原镜像和权重 |
| AsuStore 初始化返回 `-50000` | 框架模板错把命名空间写成整数列表。统一为字符串 `kv_ns_ids: '100'`，启动前校验 | [配置修复](https://github.com/xiaotangyuan528/inference-regression/commit/e529dc2bd58b9a19d7888298ce7884ba80a56597)，后续实测通过 |
| 回读 HTTP 200 且外部命中 97%，仍报事件队列溢出 | 证据采集器重复记录文件访问。每个本轮写入对象只采集首次读取，保留六项业务断言。丢失证据仍返回未完成 | [采集修复](https://github.com/xiaotangyuan528/inference-regression/commit/db186db2736ceb971b35494d1cf3225597d412ad)，144 个文件压力回放、诊断包和 rc13 均通过 |
| `EngineDeadError`、信号量与共享内存告警 | 该轮先完成 HTTP 请求，再收到 SIGTERM 并强制结束 EngineCore，随后报错。初始失败是采集溢出。保留清理告警，后续若在停服前出现需另查 | 仅确认第六轮时间顺序。仍需在连续运行时复核工作进程、显存和共享资源是否释放 |
| 手动入口和安装后服务选包、显存策略不一致 | 统一工具归档和固定清单，增加首次安装固定版本开关、自动共享预算及预检成功后手动执行。失败时保留现场，禁止自动启用定时器或发布 | [安装说明](tc02-download.md) 和 [安装入口测试](../tests/test_first_install.py)。已在隔离 Linux 演练到模拟 Docker 启动，安装后的实机闭环待验 |

### 出包、交接与合入范围

1. **注册兼容性**。rc10 在现场已分配出 76.39 GiB KV 缓存空间，失败点是主机内存注册。单卡对照只有 V2 的标志发生变化，`0x10000002` 返回 107000，`0x2` 成功。此结果限定于现场驱动、CANN 版本和缓冲区路径。模型名称无法决定是否复现。诊断包采用 V2 的映射参数，rc13 通过单独编译选择 `aclrtHostRegister`，两者是不同的处理方式。
2. **编译边界**。根工程默认开关会影响两个传输目标。没有使用把整个根构建关闭的 rc12 方案。仅在 `cmake -S kv_semantics` 独立构建目录指定 `-DASCEND_SUPPORTS_REGISTER_PIN:BOOL=OFF`，编译三份 KV Client 库并装入 Wheel。rc11 与 rc13 同源对比，`ucm/` 下 392 个条目内容相同，差异仅在 `libkv_client.so` 和 `libkv_transport.so`。`libkv_metrics.so` 也来自独立编译，字节相同。
3. **消除对旧包的依赖**。[rc13 构建](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50828237349) 验证了兼容性。日常分支 [codex/kvclient-pinned 的修复](https://github.com/xiaotangyuan528/unified-cache-management/commit/217140f59c614c0e4d56ee4474f0cda44fb6e5ae) 使用同一提交生成基础 Wheel 与 KV Client 动态库，检查 ARM64、符号依赖、注册接口、归档内容和 RECORD。明确拒绝带回 V2 的库。对外只有一个 Wheel，清单和 SHA256SUMS 用于校验。
4. **有标签但没有主构建记录**。在个人 Fork 查询到 Actions 开启，未找到部分标签对应的主运行。没有证据把原因归到仓库转移。蓝区 [补构建](../scripts/daily/wheel_recovery.py) 等待 90 秒并检查标签和源码，仅主运行缺失才调用受校验的 [ARM64 工作流](../.github/workflows/kvclient-wheel-recovery.yml)。主运行失败或取消不会绕过。经核对运行来源、制品摘要和清单后由授权出包端发布到原 Fork 的预发布页，执行机仅读取。
5. **新版验证**。[rc14 构建记录](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50835717429) 对应源码 `d157c5d69c4cba95bdff561d53615cc3b2e6a6b5`。检查 57 个依赖符号无缺失，匿名下载一致。`python3 scripts/daily/delivery.py --verify` 选中 rc14，返回 `ready / reuse / verified`。清单摘要为 `de82eee93106a42629d9cbd3cd4f56e4f26785a13256b248b47df659d5e96aba`。下一步用相同 A5 用例验证这份新包。
6. **代码归属**。框架和部署工具进 `inference-regression/main`。构建改动仅在个人 UCM Fork 的 `.github/kvclient/build_ascend.py`、`.github/kvclient/Dockerfile.ascend` 和 `.github/workflows/kvclient-ascend-candidate.yml`。社区 PR 留待后续单独评审，不携带诊断版 C++ 修改、个人版本号历史或根工程改动。

## 2026-12-21 第七轮诊断与候选构建依据

[第二版手动包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a5-hostmap-20261221.2) 使用框架 `db186db` 和 KV Client 诊断源码 `c40cdcf`，Wheel 版本 `0.0.0rc121`。从运行输出可核对两次启动分别为 200.523 秒和 191.558 秒，写入 22.177 秒，回读 19.492 秒。通过时仍要求外部缓存命中、KV Client 读取、逐层等待成功、实际读到本轮对象、回答正确和无相关错误。第六次的 97% 属于上轮观测，未作为本次判定值。

[上游默认发送缓冲区](https://github.com/ModelEngine-Group/unified-cache-management/blob/d157c5d69c4cba95bdff561d53615cc3b2e6a6b5/kv_semantics/include/kv_types.h#L226-L230) 使用 128 个 4160 字节的槽位。单槽大小已按 64 字节对齐，合计 532480 字节，与 [传输任务初始化](https://github.com/ModelEngine-Group/unified-cache-management/blob/d157c5d69c4cba95bdff561d53615cc3b2e6a6b5/kv_semantics/src/trans/task/trans_task_executor.cc#L63-L79) 和现场错误大小一致。该分配与模型名称无关。

[KV Client 独立脚本](https://github.com/ModelEngine-Group/unified-cache-management/blob/d157c5d69c4cba95bdff561d53615cc3b2e6a6b5/kv_semantics/kv_test/build.sh) 从子工程配置，未指定 `ASCEND_SUPPORTS_REGISTER_PIN`。干净构建且无额外选项时，宏未定义，进入 [aclrtHostRegister 分支](https://github.com/ModelEngine-Group/unified-cache-management/blob/d157c5d69c4cba95bdff561d53615cc3b2e6a6b5/kv_semantics/src/common/runtime/ascend/ascend_buffer.cc#L74-L90)。[UCM 根构建](https://github.com/ModelEngine-Group/unified-cache-management/blob/d157c5d69c4cba95bdff561d53615cc3b2e6a6b5/CMakeLists.txt#L21) 默认打开开关。rc10 和 rc11 的动态库均使用 V2。已有构建目录可能保留旧缓存值，最终以实际装载的动态库为准。

A5 原始源码复验采用 [rc13 独立编译脚本](https://github.com/xiaotangyuan528/unified-cache-management/blob/4d870f9d3267bd1260a99ab1df6ca9dc10ec408a/.github/kvclient/build_ascend.py)。沿用 rc11 官方源码 `9ab97778`，对照团队的 `kv_test/build.sh`，只在独立的 `kv_semantics` 构建目录显式设置 `ASCEND_SUPPORTS_REGISTER_PIN=OFF`。只读校验已发布的 rc11 包，以其 UCM 内容为基础，将三份独立编译的动态库与包元数据写入新 Wheel。核对 `libkv_transport.so` 使用普通映射接口，并检查原 UCM 文件的字节内容。全局修改选项会影响同次根构建的 UCM 传输目标，rc12 方案已停用。rc13 已独立完成第八轮验证，报告与诊断版分开保存。

## 2026-12-21 第六次联调

- Ascend 950PR 单卡探针对相同的 532480 字节锁页缓冲区做了对照。原注册参数 `0x10000002` 返回 107000。仅传 `0x2` 时，注册、获取映射指针、注销和释放均返回 0。见 [KV Client 修改](https://github.com/xiaotangyuan528/unified-cache-management/commit/c40cdcfcc528cf5b9d751676171c3e21102a5b9e) 和 [ARM64 构建记录](https://github.com/xiaotangyuan528/inference-regression/actions/runs/50817535790)。原 rc10 和 rc11 均未包含该修复。
- `3f6bf20e-f39e-4bd2-b28a-0b6a887d89d6` 使用修复版 `0.0.0rc121`、框架 `d9dd7d1`，共享 TP8，脚本编排。读请求 HTTP 200，引擎打印外部前缀命中率 97%。`readback.log` 报 `FAKE read event queue overflow`。第 1120 行请求结束，第 1121 至 1122 行进入停服，第 1151 行才出现 EngineDeadError。首次失败来自采集器。不能由命中率推定回答正确或逐层加载成功。
- 新采集器只记录每个本轮对象首次被读，继续要求实际读取、外部命中、KV Client 加载、逐层等待完成、答案正确和无读写错误。若采集异常，保留模型回复并按未完成退出。在 Linux 上对 144 个文件交替读取 36864 次，队列上限 16384。原实现溢出，修复版识别全部 144 个文件。未修改宿主机内核参数。
- [第二版手动对照包](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a5-hostmap-20261221.2) 沿用相同修复 Wheel。核对下载摘要后在原主机执行 `python3 tc02-a5.pyz /上一轮的/daily.XXXX`。读取上轮镜像和八卡分配，创建新批次和独立 FAKE 缓存，关闭通知与发布。检查 `output/readback/test-report.json`、`observations.json`、`io.json` 和最终批次结论。

## 2026-12-21 第五次联调

`9a581b79-c1b3-4712-b512-06cd3a6a04bf` 确认 `kv_ns_ids: '100'`、FAKE、逐层配置。传输初始化报主机内存错误。更早的 `ascend_buffer.cc:205` 指向主机内存映射，[CANN 107000 表示入参校验失败](https://www.hiascend.com/doc_center/source/en/CANNCommunityEdition/910/API/runtimeapi/aclcppdevg_03_1345.html)。`aclrtMallocHost` 已成功，后续调用涉及注册及获取映射指针。KV 缓存可用 76.39 GiB 与该错误分开记录。

[rc10 分配路径](https://github.com/ModelEngine-Group/unified-cache-management/blob/b186cf59affa2c137d5c932995b20eced439627b/kv_semantics/src/common/runtime/ascend/ascend_buffer.cc#L188-L215) 将锁页内存送入[通用注册函数](https://github.com/ModelEngine-Group/unified-cache-management/blob/b186cf59affa2c137d5c932995b20eced439627b/kv_semantics/src/common/runtime/ascend/ascend_buffer.cc#L72-L93)。依据 [CANN Host 内存管理](https://www.hiascend.com/document/detail/zh/CANNCommunityEdition/930beta2/API/runtimeapi/docs/zh/api_ref/11-02_host_memory_management.md)，PINNED 用于非锁页内存。实际镜像为 9.2.1，单卡探针对照结果见第六次记录。

在仍有原设备使用权的宿主机执行 `python3 scripts/daily/host_register_probe.py /绝对路径/daily.XXXX`。探针复用归档的完整镜像 ID，临时容器仅映射分配列表首卡，关闭网络，不挂模型，不重置设备。对比 MAPPED + PINNED 与 MAPPED 两组参数。两次申请均为 532480 字节加 4095 字节对齐余量。若前者返回 107000 且后者注册、取指针和回收均成功，可向 KV Client 提交按内存来源区分注册标志的修复。不能全局去掉普通内存需要的标志。探针不计作每日用例。

## 2026-12-21 第四次联调

脚本批次 `6e8c1aca-edb8-42b5-83d0-12cbb337ecb3` 已加载 54/54 个分片，报告可用 KV 缓存 76.39 GiB。首条具体异常在 `output/write-engine.log` 第 711 行。UCM 注册 KV 缓存时，AsuStore 拒绝了旧模板的整数列表 `kv_ns_ids: [100]`，返回 -50000。尚未发送推理请求。

[rc10](https://github.com/ModelEngine-Group/unified-cache-management/blob/b186cf59affa2c137d5c932995b20eced439627b/ucm/store/asu/cc/asu_store.cc#L184-L213) 和 [rc11](https://github.com/ModelEngine-Group/unified-cache-management/blob/9ab97778d52d349bc8d257a4ab346fe7ebd91959/ucm/store/asu/cc/asu_store.cc#L184-L213) 接受非空命名空间字符串或字符串映射。FAKE 模板固定为 `kv_ns_ids: "100"`，保留数字列表 `asu_ids: [1]`。命名空间在一次写入和重启回读间保持不变，通过每轮独立的 FAKE 数据目录隔离运行。两阶段均在启动前校验。共享和脚本试跑不作为正式放行证据。

## 2026-12-21 第三次联调

脚本批次 `71382605-5b8a-42e6-9cb5-e872ead86739` 的 `write-engine-argv.json` 已确认 TP8、关闭 GMM 融合且未启用专家并行。启动 186.554 秒后失败。日志第 572 行及下游编译栈指向 `swiglu_quant.py` 的 `tl.sigmoid(x1)`，内部指数运算不接受 BF16。引擎在显存探测用的模拟前向过程中触发此错误，未执行缓存测试。

修复来自 vLLM-Ascend 官方已合入的 [PR #19519](https://github.com/vllm-project/vllm-ascend/pull/19519)。看护仓的[构建脚本](../docker/daily/ascend_swiglu.py)把这一行修复应用到固定的 0.30.0 镜像，修改后的 `swiglu_quant.py` 与[上游提交](https://github.com/vllm-project/vllm-ascend/blob/06aac4532fc338f4db85c4cc71a0d84074de5f15/vllm_ascend/ops/triton/activation/swiglu_quant.py#L45)一致。修复针对 Triton 的 BF16 输入，适用于走该算子路径的模型。它将 sigmoid 的输入临时转换为 FP32。保留 W8A8 权重、全局数据类型与输出类型。在独立 Docker 层核验 v0.30.0 原文件与修复结果的 SHA-256，已修复时无需重复改动，未知文件拒绝修改。原基础镜像和已固定的成品镜像不变。后续 A5 联调已越过该编译阶段。

## 2026-12-21 第二次联调

A5 批次 `feea54f9-5195-4bcc-9e2b-4e8be8835867` 使用脚本模式、TP8、W8A8 和 rc10。下载、安装通过，首次启动 182.513 秒后退出。现场 `output/write-engine.log` 第 658 行记录 `aclnnDequantSwigluQuantV2` 的 `EZ0026`，clamp_limit 收到 0。未进入业务请求。

[vLLM-Ascend v0.30.0 的 W8A8 路径](https://github.com/vllm-project/vllm-ascend/blob/v0.30.0/vllm_ascend/quantization/methods/w8a8/w8a8_dynamic.py#L441-L476)表明第 474 行位于 MC2 分支。对照测试只在 A5 的 MiniMax W8A8 环境配置中关闭专家并行，保留 TP8 和关闭 GMM 融合的设置。该版本在[未启用专家并行时选择 ALLGATHER](https://github.com/vllm-project/vllm-ascend/blob/v0.30.0/vllm_ascend/ascend_forward_context.py#L397-L399)。不改权重或算子参数。A2 和 A3 的专家并行保持开启。第七次已通过两次推理和缓存检查，试跑不验证 EP 性能。

## 现场问题与处理

| 现象 | 是否属于 Bug | 原因与处理 | 复核结果 |
|---|---|---|---|
| 第一次下载脚本报 `curl (60)`，证书链中有自签名证书 | 否，站点信任链问题 | 现场未能用当前信任库建立 TLS 信任。仅对本轮公开下载设置临时例外，单独核对脚本 SHA-256、固定源码提交、工具包及候选清单摘要。正式部署应补齐可信 CA | 已看到脚本和工具包摘要校验成功。尚未确认站点证书链已修复 |
| 看到 `FETCH_HEAD` 后一段时间没有新输出 | 可用性问题 | 原命令静默下载约 237 MB 的工具包。新入口增加下载前提示，支持指定已下载的 `TC02_TOOLS_ARCHIVE`，复用前重新校验 | 现场确认复用旧文件成功。包名含 A2，只复用其中的 ARM64 工具，基础镜像仍为 A5 |
| 八张健康卡全部报“健康异常或 HBM 信息缺失” | **是，环境层解析缺陷** | 旧解析器要求卡号与型号同列，进程行带 Chip。现场 950PR 分列且不带 Chip。统一修复[设备观测](../scripts/daily/ascend_devices.py)，保留 A2 格式 | 用现场表格回放可识别 8 张卡及 6 号卡已有进程。第二次现场输出已正确显示每卡剩余显存 |
| 独占策略不允许卡上有进程，最初的手动入口也无法指定共享 | 独占拦截符合设计，手动入口缺少共享选项 | 经现场确认允许共用后，用 `TC02_SHARED=1` 将本轮共享选择传给首次检查、计划预览和实际执行。保留原进程，不改正式站点 | 已用模拟进程表覆盖共享、独占、信息缺失和退出清理。资源检查仍然生效 |
| 共享后要求每卡 111,412 MB，现场只剩 76,658 至 76,957 MB | 否，预算超出当时的空闲量 | 原比例 0.85 按整卡容量计算。增加临时参数 `TC02_GPU_MEMORY_UTILIZATION=0.50`，同时改变预检、首次启动和回读重启的参数 | 按现场快照回放，0.85 拦截，0.50 通过预检。已验证计划传入 `--gpu-memory-utilization 0.5`，后续启动已进入权重加载和算子初始化 |

## 两次显存快照

两次采样时刻不同。卡上其他任务的显存用量可能变化，不能根据第一次的进程表推断第二次占用来源。

| 采样 | 现场观察 | 可以得出的结论 |
|---|---|---|
| 第一次，原始 `npu-smi 25.6.0` | 8 张 Ascend950PR，单卡总量 131,072 MB，健康均为 OK。6 号卡已用 5,580 MB，剩余 125,492 MB，有一个进程显示使用 306 MB | 旧解析器误报。修复后同一快照满足 85% 的显存要求，按独占策略仍会拦截 6 号卡 |
| 第二次，修复后的预检 | 0 至 7 号卡分别剩余 76,937、76,956、76,953、76,957、76,937、76,955、76,658、76,940 MB | 原预算对每张卡均过高。按 50% 预算，最紧张的卡仍有 11,122 MB 的理论差额 |

预检最低要求取配置下限与整卡容量乘以显存比例向上取整后的较大值。本次 A5 下限为 50,000 MB。按 85% 计算为 111,412 MB，按 50% 计算为 65,536 MB。差额只对采样时刻有效。框架没有预占这部分显存，权重、通信缓冲区、激活及 KV Cache 的实际用量还要看引擎日志。

## 现场首次启动失败

脚本批次 `batch.qkd3nxp5` 的运行 ID 为 `d7bf8576-c7d8-4150-8b82-72969542c128`。看 `output/write-engine.log` 的第 528–554 行，八个 Worker 各报告 27.0835 GB 的权重加载量。第 658 行首次报 `aclnnGroupedMatmulSwigluQuantWeightNZ` 的配置缺失，错误码 `EZ1013`。本轮 50% 预算通过了预检，日志没有显示本次因显存不足退出。

| 核对项 | 结果 |
|---|---|
| 实际环境 | Ascend950PR，vLLM 和 vLLM-Ascend 0.30.0，torch-npu 2.10.0.post7，CANN 9.2.1。现场 ascend950 目录列出 V2 算子。 |
| 故障定位 | [W8A8 动态量化实现](https://github.com/vllm-project/vllm-ascend/blob/v0.30.0/vllm_ascend/quantization/methods/w8a8/w8a8_dynamic.py#L407-L485) 在融合路径直接调 WeightNZ。运行时没有找到其 JSON 配置。当前属于引擎与算子兼容问题，尚不能据此判定 KV Client 功能失败。 |
| 本轮调整 | 仅 [A5 的 W8A8 参数](../environments/profiles/a5/profile.minimax-w8a8-tp8.yaml) 关闭 `fusion_ops_gmmswigluquant`，使用引擎已有的拆分计算路径。保留原权重、TP8、专家并行、逐层缓存和同一候选包。不改镜像内源码，不重命名算子文件。 |
| 复测证据 | 在 `plan.json` 核对 `engineOptions`。在写入与回读两次启动的 `*-argv.json` 中核对 `--additional-config` 和显存比例。须继续核对模型答案、逐层写入、外部命中和加载完成。 |

## 换到 A3 是否复现

同一个客户端和模型可以复用。引擎镜像及其编译出的算子需要匹配硬件。以下结论针对 vLLM-Ascend 0.30.0 的源码，未在 A3 实跑。

| 环境 | 能从上游确认的内容 | 本仓库的处理 |
|---|---|---|
| A3，910_93 | [A3 编译清单](https://github.com/vllm-project/vllm-ascend/blob/v0.30.0/csrc/build_aclnn.sh#L142-L194)包含 `grouped_matmul_swiglu_quant`，[算子注册](https://github.com/vllm-project/vllm-ascend/blob/v0.30.0/csrc/gmm/grouped_matmul_swiglu_quant/op_host/grouped_matmul_swiglu_quant_def.cpp#L67-L68)包含 `ascend910_93`。[CANN 支持表](https://www.hiascend.com/document/detail/en/CANNCommunityEdition/910/API/aolapi/context/ops-transformer/aclnnGroupedMatmulSwigluQuantWeightNZ.md)列有 A3。 | 选 A3 配套镜像，按默认融合路径预热并完成一次实际请求，再执行整条 TC-02。若镜像缺少算子或搜索路径失效，仍可能报同样的错。 |
| A5，950PR | [A5 编译清单](https://github.com/vllm-project/vllm-ascend/blob/v0.30.0/csrc/build_aclnn.sh#L195-L232)未包含这一自定义算子。CANN 目录中的 V2 与当前 W8A8 分支请求的 WeightNZ 不能仅凭名称近似就当成同一实现。 | 在该权重的环境配置中关闭这一项融合，保留其他启动参数。验证时分别记录服务就绪、推理、缓存写入与重启回读。 |

在目标机替换镜像时，记录镜像 ID、驱动、CANN 和 vLLM-Ascend 版本，检查算子目录与模型预热结果。只发现文件不能证明算子可执行。无需从 A5 复制 JSON 或动态库到 A3。

## 测试范围与复现

- 基础镜像 `quay.io/ascend/vllm-ascend:v0.30.0-a5`，现场为 ARM64、Python 3.12.16。已确认模块版本和权重加载，拆分算子兼容性仍需实跑。
- 模型为 MiniMax-M2.7 W8A8-QuaRot，TP8，UCM Connector 经 KV Client 访问 FAKE。沿用 TC-02 的逐层写入、引擎重启、外部命中、逐层加载与回答校验。
- [当前手动入口](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261222.1/manual-tc02.sh)默认使用已验证的候选 `0.1.0rc13`。早期 A5 现场记录使用 rc10，第六和第七次使用独立诊断包。离线 DSH 自检只检查镜像工具。实际批次从 `DAILY_MODE=script` 起算，关闭通知、定时和发布。`TC02_TOOLS_ARCHIVE` 可指定已有工具包，仍会核对摘要。
- A5 默认共享。程序只检查已分配的卡，按最小空闲值减去预留量，再向下取整到 GiB，最后以配置的比例为上限。现场 76,658 MiB 的样本可用 66 GiB，换算为 0.515625。启动前仍要求每张卡至少空闲 75,776 MiB。快照在本轮 `hbm.json`，其他进程仍可能改变实际可用量。
- 首次排查建议固定原比例对照，后续使用自动预算。以下命令任选一条，不并行运行。

```bash
# 只改融合开关，复用上轮 50% 预算
TC02_GPU_MEMORY_UTILIZATION=0.50 bash deploy/daily/manual-tc02.sh a5
# 共享，自动预算，默认预留 8 GiB
bash deploy/daily/manual-tc02.sh a5
# 仅调整每卡预留，不能与固定比例一起指定
TC02_HBM_RESERVE_GIB=12 bash deploy/daily/manual-tc02.sh a5
# 显式独占，恢复环境显存预算，要求八卡空闲
TC02_SHARED=0 bash deploy/daily/manual-tc02.sh a5
```

[设备与共享策略回归](../tests/test_shared_tc02.py)覆盖现场格式、两次空闲量、异常卡和预算边界。工作站用真实候选包和模拟设备、模拟 Docker 演练至容器调用处。后续每轮独立保存 `BATCH_REPORT`、`RUN_ID`、镜像完整 ID、两阶段引擎日志和用例报告。缺少上述运行证据时保持 **未完成**，不能计作业务失败、DSH 验收或 RC 放行。

## 变更与回归定位

早期[手动入口 3b10055](https://github.com/xiaotangyuan528/inference-regression/blob/3b10055a62fcf4426fdb0a4660913ff9f0250737/deploy/daily/manual-tc02.sh)固定[运行代码 1e00bdb](https://github.com/xiaotangyuan528/inference-regression/commit/1e00bdba71c67a5678a7c3962f87a1bdd9e2f973)。已核对 GitHub 下载摘要、A5 预算和 A2 参数隔离。下面保留早期处理记录。

| 变更 | 对应文件与证据 |
|---|---|
| [950PR 表格修复](https://github.com/xiaotangyuan528/inference-regression/commit/c2dcf7dd308e64bb2057278bd9d53b0a802ed335) | 设备解析和临时预检兼容两种卡表。独占时仍须空闲，缺失进程表或异常健康状态仍阻断 |
| [共享试跑](https://github.com/xiaotangyuan528/inference-regression/commit/35acd28c1a290a6a29390247bafaa8d2f691a563) | 显式选择后在首次检查、计划和实际运行应用同一共享策略 |
| [显存预算](https://github.com/xiaotangyuan528/inference-regression/commit/89c5db833b031298bc9ccc2fc7c6110e9d76a333)与[手动入口](https://github.com/xiaotangyuan528/inference-regression/commit/97ed8f3eeac0065cb8bf197375cc901d95372c93) | 共享时可以指定比例。比例无效或单卡预算不足即停止，[分支回归汇总](daily-decoupling-review.md#共享显存调整后的回归)记录离线验证范围 |
