from contextlib import suppress
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

from host_paths import XIAOLUBAN

session = Path(sys.argv[1])
token = os.environ.get("UCM_XIAOLUBAN_TOKEN", "").strip()
receiver = os.environ.get("UCM_XIAOLUBAN_RECEIVER", "").strip()
if not token or not receiver:
    raise SystemExit("未配置小鲁班 Token 或接收人")

batch = session / "summary.json"
if batch.is_file():
    data = json.loads(batch.read_text())
    lines = [f"【KV Client 每日看护】{data['status']} · {data['phase']}"]
    if data.get("source"):
        lines.append("KV Client 提交 " + data["source"][:12])
    for kind, repo in data.get("repositories", {}).items():
        lines.append(f"{kind} {repo.get('version', '-')} · {repo['phase']} · {repo['status']}")
    for name, row in data.get("cases", {}).items():
        lines.append(f"{name} {row['status']} · {row['phase']} {row.get('runId', '')}")
    if data.get("rc"):
        lines.append(f"UCM RC {data['rc']['status']} {data['rc'].get('checking', '')}")
    lines.append(str(batch))
else:
    # A legacy single-session notification has no batch summary.
    run_id = (session / "run-id").read_text().strip()
    mode = (session / "mode").read_text().strip()
    report = session / run_id / "result.json" if run_id else None
    result = {}
    if report and report.is_file():
        with suppress(OSError, ValueError):
            result = json.loads(report.read_text(encoding="utf-8"))

    summary_path = session / "daily-result.json"
    summary = json.loads(summary_path.read_text()) if summary_path.is_file() else result
    label = "任务完成" if sys.argv[2] == "0" else "任务异常"
    lines = [f"【KV Client 每日构建】{mode.upper()} {label}",
             f"结果：{summary.get('status', '未生成报告')}，退出码：{sys.argv[2]}"]
    for name, state in result.get("steps", {}).items():
        if state["state"] in {"failed", "incomplete"}:
            lines.append(f"异常步骤：{name}，步骤退出码：{state.get('exitCode')}")
    if not result:
        phase_file = session / "final-phase.txt"
        if phase_file.is_file():
            lines.append(f"异常阶段：{phase_file.read_text().strip()}")
    if run_id:
        lines.append(f"运行 ID：{run_id}")
    lines.append(f"证据路径：{report if report and report.is_file() else session}")

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

request = urllib.request.Request(
    XIAOLUBAN,
    data=json.dumps({"content": "\n".join(lines), "receiver": receiver, "auth": token},
                    ensure_ascii=False).encode("utf-8"),
    headers={"Content-Type": "application/json; charset=utf-8"},
    method="POST",
)
try:
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=10) as response:
        status = response.status
        body = response.read(65536)
except urllib.error.HTTPError as error:
    raise SystemExit(f"小鲁班 HTTP 请求失败：{error.code}") from None
except (OSError, urllib.error.URLError):
    raise SystemExit("小鲁班连接失败或超时") from None

try:
    reply = json.loads(body)
except ValueError:
    reply = None
if not isinstance(reply, dict) or reply.get("success") is not True:
    raise SystemExit(f"HTTP {status}，响应未明确确认发送成功")
print(f"HTTP {status}，小鲁班接口确认发送成功")
