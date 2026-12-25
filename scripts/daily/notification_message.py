"""Render archived, non-secret fields. Channels only handle transport."""
from contextlib import suppress
import json


def render(session, code):
    batch = session / "summary.json"
    if batch.is_file():
        data = json.loads(batch.read_text())
        lines = [f"【KV Client 每日看护】{data['status']} · {data['phase']}"]
        if data.get("source"):
            lines.append("KV Client 提交 " + data["source"][:12])
        for kind, repo in data.get("repositories", {}).items():
            lines.append(f"{kind} {repo.get('version', '-')} · {repo['phase']} · {repo['status']}")
        for name, row in data.get("cases", {}).items():
            kind = data.get("artifacts", {}).get(name)
            item = data.get("candidates", {}).get(kind)
            detail = f" · {kind} {item['version']} {item['source_sha'][:12]}" if item else ""
            lines.append(f"{name} {row['status']} · {row['phase']} {row.get('runId', '')}{detail}")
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
        label = "任务完成" if code == "0" else "任务异常"
        lines = [f"【KV Client 每日构建】{mode.upper()} {label}",
                 f"结果：{summary.get('status', '未生成报告')}，退出码：{code}"]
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
    return "\n".join(lines)
