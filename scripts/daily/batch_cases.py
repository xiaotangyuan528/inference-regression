"""Isolate each selected Docker job and collect its first failure without aborting peers."""
from dataclasses import dataclass
from pathlib import Path
import sys
import time
from typing import Callable

from batch_record import blocked, describe, save
import host_paths
import matrix
import artifact_specs
import notification_channels as channels
import preflight
import progress
import public_downloads
import nightly_github


def child_environment(env):
    # All downloads were staged by the host. Never pass its credentials to case executors.
    host_only = {"UCM_BUILD_TOKEN_FILE", "UCM_RC_TOKEN_FILE", *channels.HOST_ONLY,
                 "UCM_CANDIDATE_MIRROR", "UCM_DAILY_WHEEL_CHANNEL", nightly_github.TOKEN_FILE, nightly_github.USER,
                 nightly_github.DISPATCH, public_downloads.SWITCH, *public_downloads.PINS.values()}
    return {k: v for k, v in env.items() if k not in host_only
            and k.lower() not in ("https_proxy", "http_proxy", "all_proxy")}


def selected_rows(rows, resources_by_case, result, env):
    ready = {}
    for name, resources in resources_by_case.items():
        kind = result["artifacts"][name]
        item = result["candidates"].get(kind)
        if (not isinstance(item, dict) or not all(isinstance(item.get(key), str) and item[key]
                                                  for key in ("base", "lock"))):
            issue = result["repositories"].get(kind)
            if not isinstance(issue, dict):
                issue = {}
            entry = blocked("release-" + str(issue.get("phase", "selection")), issue.get("error", "候选来源或摘要缺失"))
            result["cases"][name] = dict(entry, resources=resources)
            continue
        env[artifact_specs.get(kind).base] = item["base"]
        ready[name] = dict(rows[name], manifest_lock=item["lock"], candidate=item)
    return ready


def complete(name, row, entry, run_dir, rc):
    if not run_dir:
        if rc == 0:
            entry.update(workflowStatus=entry.get("status"), status="incomplete", phase="report-validation",
                         error="缺少有效的运行目录和任务证据")
            return 2
        return rc
    entry.update(session=str(run_dir.parent), runId=run_dir.name)
    try:
        state = progress.object_at(run_dir / "result.json") or progress.object_at(run_dir / "state.json")
        if not isinstance(state, dict):
            raise ValueError("Invalid step evidence")
        entry.update(progress.details(run_dir, entry["phase"], state.get("steps", {})))
        if entry.get("failure"):
            entry.setdefault("error", entry["failure"]["message"])
            print(f"[{name}] {entry['phase']} {entry['error']}，日志 {run_dir / entry['failure']['log']}",
                  file=sys.stderr, flush=True)
        if entry["stepDurationsSeconds"]:
            elapsed = " ".join(f"{k}={v:g}s" for k, v in entry["stepDurationsSeconds"].items())
            print(f"[{name}] 各步骤耗时 {elapsed}", flush=True)
    except Exception as exc:
        entry["progressWarning"] = describe(exc)
        if rc == 0:
            entry.update(workflowStatus=entry["status"], status="incomplete", phase="report-validation",
                         error="无法读取任务状态或步骤耗时")
            rc = 2
    # Always attempt the release check, even when diagnostic logs are malformed.
    try:
        entry["release"] = preflight.release_state(entry["runId"], row, entry.get("resources"))
        if not isinstance(entry["release"], dict) or not entry["release"].get("status"):
            raise ValueError("资源释放记录无效")
    except Exception as exc:
        entry["release"] = {"status": "unknown", "error": describe(exc)}
    if entry["release"]["status"] != "observed":
        print(f"[{name}] 资源释放未确认 {entry['release']['status']}，未终止其他进程", file=sys.stderr)
        if rc == 0:
            entry.update(workflowStatus=entry["status"], status="incomplete", phase="resource-release",
                         error="资源释放未确认，未终止其他进程")
            rc = 2
    return rc


@dataclass
class CaseRunner:
    folder: Path
    result: dict
    rows: dict
    resources: dict
    catalog: object
    check: bool
    staging: object
    execute: Callable

    def checkpoint(self):
        save(self.folder / "summary.json", self.result)

    def invalid(self, name, exc):
        self.result["cases"][name] = dict(blocked("configuration", describe(exc)), resources=self.resources[name])
        self.checkpoint()

    def __call__(self, name, cmd, child):
        entry = self.result["cases"][name] = dict(status="incomplete", phase="preflight", resources=self.resources[name])
        row = self.rows[name]
        started = time.monotonic()
        self.checkpoint()
        rc = 2
        try:
            if not self.check:
                child["UCM_STAGED_CANDIDATE"] = str(Path(self.staging.name) / self.result["artifacts"][name])
            rc = self.execute(name, row, cmd, child, self.folder, entry, self.check, self.catalog)
        except Exception as exc:
            entry.update(status="incomplete", error=describe(exc))
            if isinstance(exc, host_paths.Problems):
                entry["issues"] = exc.issues
        if not self.check:
            try:
                run_dir = progress.identify(self.folder / name, self.result["mode"])
                rc = complete(name, row, entry, run_dir, rc)
            except Exception as exc:
                entry["progressWarning"] = describe(exc)
                if rc == 0:
                    rc = 2
                    entry.update(status="incomplete", phase="report-validation", error=describe(exc))
        entry.update(durationSeconds=round(time.monotonic() - started, 3), exitCode=rc)
        self.checkpoint()
        return rc


def run(folder, result, rows, available, catalog, check, staging, env, execute, mode):
    ready = selected_rows(rows, available, result, env)
    result["phase"] = "cases"
    runner = CaseRunner(folder, result, ready, available, catalog, check, staging, execute)
    runner.checkpoint()
    code = matrix.submit(ready, child_environment(env), runner=runner, mode=mode,
                         on_invalid=runner.invalid) if ready else 2
    enabled = set(result["enabledCases"])
    if code != 3 and (set(result["cases"]) != enabled or set(ready) != enabled):
        code = 2
    status = {0: "ready" if check else "passed", 1: "failed", 2: "incomplete", 3: "workflow_error"}[code]
    result.update(status=status, caseStatus=status)
    return code
