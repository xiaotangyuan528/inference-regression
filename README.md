# 推理回归测试框架原型

**A5 四用例每日看护**　[升级与核验](docs/a5-ucm-daily.md#正式四用例站点) · [正式清单](config/sites/a5-daily.json) · [北京时间排期](docs/beijing-schedule.md)。Script 依次运行 TC-01 → TC-02 → TC-03 → TC-04。前两组共用一份当日 Wheel，后两组共用已核对的 Mooncake 插件，各自管理 Master。[12 月 26 日 13:00 正式批次](docs/daily-harness-design.md#四用例正式定时结果)已通过。A5 正式站点当前安排在每天北京时间 09:40。

**A5 双用例兼容配置**　[追加 TC-01 或首次安装](docs/a5-ucm-daily.md) · [站点配置](config/a5-ucm-site.json)。先运行 MiniMax 逐层读写，再运行 DeepSeek 整 Block 读写，每批只取一份 A5 Nightly Wheel。[查看进度](docs/a5-ucm-daily.md#查看当前进度) · [确认账号取包](docs/nightly-wheel.md#验证最近一批是否用了站点令牌) · [北京时间排期](docs/beijing-schedule.md)。

**A5 三用例独立联调**　[一键试跑与查看结果](docs/a5-assembly-trial.md) · [组装与隔离设计](docs/daily-harness-design.md#制品组装与用例隔离方案)。TC-02、TC-01 复用当天 Nightly Wheel，TC-03 独立取固定 Mooncake 插件。按北京时间和批次归档，正式站点的指派和排期保持不变。

**MiniMax-M2.7 每日看护**　[在 A5 上运行 TC-02](docs/tc02-a5-nightly.md) · [出包与取包规则](docs/nightly-wheel.md) · [下载 install.py](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.3/install.py)。使用 `python3 install.py --verify-nightly --environment a5` 在本机检查当日 A5 包。A2 使用 `--environment a2`。预检和手动执行遇到缺包时，对应制品的使用方直接报未完成。正式定时服务可按配置等待，本仓库的 A2、A5 正式站点可分别启用[缺包补构建](docs/nightly-wheel.md#双机型定时补包)。

**A5 首次安装**　使用下载并核对过的 Release 安装器，执行 `python3 install.py --nightly --environment a5 --mode script --notify off --import-https-proxy-if-set`。新装、升级共用同一份归档和框架提交，默认不启用定时器。历史 rc13 已在 A5 手动验证写入 4/4、回读 6/6，参见[问题复盘与证据](docs/tc02-a5-trial.md)。

**已安装站点**　执行 `python3 install.py --upgrade --nightly` 沿用模型、镜像和编排策略。安装或升级后，用 `bash /opt/inference-regression/deploy/daily/tc02.sh manual` 手动试跑，或按[定时部署说明](docs/tc02-a5-nightly.md#从手动联调到每日运行)核对时钟。新站点的原生日历默认北京时间 03:00。已启用补偿调度的 A5 请按[现有站点说明](docs/beijing-schedule.md)核对时间。`python3 /opt/inference-regression/daily.py report --verify --service` 核对归档和触发来源。指定 RC 复验见[升级说明](docs/tc02-download.md#更新已有站点)。

**A2 已部署站点**　[升级 .5、.6、.7](docs/tc02-download.md#更新已有站点) · [配置代理、通知和下载证书](docs/tc02-download.md#已有站点的通知代理和证书)。新装默认关闭通知，原站点保留原设置。

**A2 每日四组**　[正式站点模板](config/a2-site.json)按 TC-01 → TC-02 → TC-03 → TC-04 串行运行，默认 Script、共享卡和 FAKE。用 `python3 daily.py plan --config config/a2-site.json` 离线预览。上机前需准备[四组镜像和权重](docs/a2-model-feasibility.md#四组候选配置)，再按[多用例部署说明](docs/nightly.md#多用例站点首次安装)使用包含本次改动的安装包。旧版安装器不包含这份清单。

**单镜像部署 TC-02**　[下载 install.py](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.3/install.py)，在 A2 宿主机以 root 运行 `python3 install.py --mode script`。新安装默认用脚本编排，不需要 DSH 网关。预检通过后执行 `python3 /opt/inference-regression/daily.py run`。只需转移文件时，用 `python3 install.py --download-only` 生成目录，到 A2 后运行同一安装命令。首次部署默认检查 `/data/models/MiniMax-M2.7-w8a8-QuaRot`，权重直接存放在 `/data/models` 也支持。先检查可运行 `python3 install.py --check --image 本机基础镜像`，已有站点使用 `python3 install.py --check`。不会自动启用定时器。

[A5 / A2 手动试跑](https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261226.3/manual-tc02.sh) · [TC-02 安装包和 SHA-256](https://github.com/xiaotangyuan528/inference-regression/releases/tag/tc02-a2-20261226.3) · [下载、安装与定时验收](docs/tc02-download.md)。普通取包只需读取权限。上方 12 月 26 日安装包仅支持 A5 补包。A2 补包需使用已接入 `5c4d910` 的看护版本，并[配置专用令牌](docs/nightly-wheel.md#双机型定时补包)。

控制层按 Workflow 协调环境和任务，支持确定性编排与受约束的 Agent 决策。
每日看护使用固定 Docker 镜像，支持脚本和 DSH。普通升级保留原站点清单。A2 四组的前两组共用当天 Nightly Wheel，后两组共用固定 Mooncake 插件。TC-05 独立，四组通过不会触发周级 RC。GitHub 写入默认关闭，A2 定时全流程待验收。

正式每日看护见[从 A2 单组运行到蓝区多组部署](docs/nightly.md)。无卡开发可运行[离线回归和候选包校验](docs/nightly.md#5-无卡复测)。下方快速开始用于框架原型测试。

## 维护每日用例

从[用例目录](testcases/README.md)查看五组配置、测试步骤和通过条件。运行顺序由[套件清单](testcases/kvclient/suite.yaml)决定，站点文件只需绑定机器的镜像和权重。已有能力下新增或停用场景只改测试目录。详见[框架设计与阶段验证](docs/daily-harness-design.md)。

源码开发环境用 `python3 -m pip install -r requirements-daily.txt` 安装解析依赖，离线包已内置。从仓库根目录运行 `python3 scripts/daily/nightly.py --plan` 查看计划，不启动实际任务。

## 快速开始

需要 Node.js 22+、Docker 和本机已有的 Linux 镜像（包含 /bin/sh 与 awk）。
默认镜像 ucm-cpu-validation:v2 是本机实验镜像，不是公开发布依赖；其他机器请修改 config.json 的 image。
下方原型使用 --pull never。正式每日看护支持按镜像摘要拉取。

```powershell
node cli.mjs run script success
node cli.mjs run script failed-test
node cli.mjs run script missing-report
```

可以从任意目录通过 cli.mjs 的绝对路径启动。
默认配置相对 CLI 文件定位；--config 相对调用者当前目录定位；
配置中的 taskScript、taskCwd、workflow、runsDir、mounts.source 相对配置文件所在目录定位。

| 退出码 | 含义 |
| --- | --- |
| 0 | 全部必需步骤完成、报告合法且无失败、清理确认成功 |
| 1 | 已执行测试报告包含失败断言 |
| 2 | 构建或环境失败、超时、中断、报告缺失/非法、全跳过或清理未确认 |
| 3 | 乱序、重复步骤、提前结束等编排规则被违反 |

构建命令退出 7 保留在步骤记录中，框架退出 2；它不代表已验证的业务断言失败。
存在多个问题时优先级为 3 > 2 > 1 > 0，详细原因不会被丢弃。

## 配置与任务接口

- config.json：镜像、任务脚本、超时、输出根目录与 resourceKey。
- workflow.json：任意步骤列表；needs 要求依赖成功，after 只要求依赖结束。
- tasks/：脚本接收步骤名和场景参数，向 RUN_OUTPUT 写入产物与报告。
- lib/：配置、状态、结果和 Agent 协议；adapters.mjs 负责执行与清理。

步骤按拓扑顺序配置。未指定 after 时默认等待上一项，archive 也不会提前执行。
reports 显式列出该步骤必须生成的相对报告路径。不同步骤应使用不同报告文件。
报告格式：

```json
{"checked":10,"passed":8,"failed":0,"skipped":2}
```

skipped 可省略；所有计数必须为非负安全整数，checked 等于三项之和，至少一项实际执行。
无报告的构建/归档步骤只校验退出码；测试步骤必须配置 reports，框架不能从脚本名字推断覆盖范围。

配置优先级：REGRESSION_ADAPTER、REGRESSION_IMAGE、REGRESSION_TIMEOUT_MS、REGRESSION_RUNS_DIR 环境变量 > 配置 > 默认值。
资源锁作用域为同一 runsDir 和 resourceKey；多机器必须另配统一资源协调。
Docker 任务只挂载脚本（只读）、输出目录（可写）及显式 mounts，不挂载整个项目。
镜像内工作文件默认短期存在，跨步骤制品通过 RUN_OUTPUT 传递。

## Agent / dsh 模式

此次修复改变了旧的宿主机 dsh 接口，迁移见 [设计文档](docs/design.md)。

dsh 运行在单独的决策容器中，只返回下一步 run / tail / finish 的 JSON。
控制器校验依赖后执行任务。决策容器不挂载宿主源码、报告或 Docker socket。
需先准备包含 dsh 或协议包装入口的镜像，并配置：

```json
{
  "dsh": {
    "image": "your-dsh-image:verified",
    "command": ["your-decision-entrypoint"],
    "envNames": [],
    "network": "bridge",
    "timeoutMs": 180000,
    "maxDecisions": 16
  }
}
```

command 接收最后一个参数作为提示，必须输出且只输出一行决策 JSON，例如：
`{"action":"run","step":"build"}`。可以有非 JSON 诊断行。
真实 dsh 的 CLI 参数、模型认证和输出包装须在目标镜像内联调，不承诺默认示例参数适用于任何版本。
凭据只从列入 envNames 的环境变量注入；不要写进配置。
每个决策启动独立容器，状态由控制器传入，暂不保持 Web UI 会话。

```powershell
node cli.mjs run dsh success
```

本轮已验证隔离决策协议，使用的是 Python 模拟 Agent；真实 dsh、模型 API 和 Web UI 尚未联调。
这不是把已验证的脚本运行结果等同于真实 dsh 编排通过。

## 报告与恢复

每次生成 runs/<run_id>/manifest.json、state.json、步骤记录和日志、output/、result.json。
manifest 保存本次 Workflow 与配置快照。完整日志保留在磁盘；Agent 最多收到末尾 4 KiB / 50 行，决策输出解析上限 64 KiB。

```powershell
node cli.mjs tail <run_id> build
node cli.mjs cleanup <run_id>
```

正常失败或超时会尝试清理并复查同 run_id 的容器。
SIGINT/SIGTERM 会请求停止；强制杀进程、断电不能保证 finally 执行。
确认原控制器已退出后，使用相同 --config 执行 cleanup；恢复成功才释放资源锁，记录 recovery.json，不把原失败改为成功。
没有 result.json 的运行不能视为成功。资源锁残留时不得直接删除锁后继续占用同一设备。
process 适配器只负责受控前台进程；生产任务禁止自行后台化，外部资源由任务或平台回收。

## 回归验证

```powershell
node --test tests/regression.test.mjs
node --test tests/docker.test.mjs
```

Docker 集成测试另外需要镜像内有 Python3（模拟 Agent）。
测试运行从项目外目录启动 CLI，覆盖异常分类、超时、乱序、额外步骤、强制终止后的恢复。
具体结果和边界见 [修复验证记录](docs/validation.md)。
