"""Isolate each selected Docker job and collect its first failure without aborting peers."""
import workspace
from contextlib import contextmanager
import assembly
import mooncake_master
from dataclasses import dataclass
from pathlib import Path
import sys
import time
from typing import Callable

from batch_record import blocked, describe, save
import host_paths
import ascend_devices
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
                 "GITHUB_TOKEN", "GH_TOKEN", "GITHUB_PAT", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN",
                 "UCM_DAILY_REPLAY_WHEEL", "UCM_CANDIDATE_MIRROR", "UCM_DAILY_WHEEL_CHANNEL", nightly_github.TOKEN_FILE, nightly_github.USER,
                 nightly_github.DISPATCH, public_downloads.SWITCH, *public_downloads.PINS.values()}
    return {k: v for k, v in env.items() if k not in host_only
            and k.lower() not in ("https_proxy", "http_proxy", "all_proxy", "no_proxy")}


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
        if (not isinstance(entry["release"], dict) or not entry["release"].get("status")
                or (entry["release"]["status"] == "observed" and entry["release"].get("containerRemoved") is not True)):
            raise ValueError("资源释放记录无效")
    except Exception as exc:
        entry["release"] = {"status": "unknown", "error": describe(exc)}
    if entry["release"]["status"] != "observed":
        print(f"[{name}] 资源释放未确认 {entry['release']['status']}，未终止其他进程", file=sys.stderr)
        if rc:
            secondary(entry, "resource-release", entry["release"].get("error", "资源释放未确认"))
        if rc == 0:
            entry.update(workflowStatus=entry["status"], status="incomplete", phase="resource-release",
                         error="资源释放未确认，未终止其他进程")
            rc = 2
    return rc


def secondary(entry, phase, error):
    entry.setdefault("secondaryErrors", []).append(dict(phase=phase, error=error))


@contextmanager
def services(folder, name, row, child, entry):
    if row.get("master_policy") != "managed":
        yield
        return
    entry["phase"] = "master-start"
    state = entry["master"] = {}
    config = workspace.ensure(workspace.case_folder(folder, name) / "config")
    path = mooncake_master.configure(config, row, row["port"])
    child["UCM_MOONCAKE_CONFIG"] = str(path)
    with mooncake_master.master(row["image"], path, state, avoid_port=row["port"]):
        entry["phase"] = "preflight"
        yield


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

    def check_handoff(self, row):
        # A different input group can create a new runner. Keep using the batch's frozen assignments.
        devices = set(row["devices"].split(","))
        for previous, entry in self.result["cases"].items():
            if entry.get("release", {}).get("status") not in ("container-still-present", "unverified", "unknown"):
                continue
            overlap = devices.intersection(self.result["instances"][previous]["devices"].split(","))
            if overlap and ascend_devices.container_present(entry["runId"]):
                raise ValueError(f"{previous} 容器仍存在，暂不复用 NPU {','.join(sorted(overlap))}")

    def __call__(self, name, cmd, child):
        entry = self.result["cases"][name] = dict(status="incomplete", phase="preflight", resources=self.resources[name])
        row = self.rows[name]
        started = time.monotonic()
        if not self.check:
            self.result.setdefault("executionOrder", []).append(name)
        self.checkpoint()
        rc = 2
        try:
            if not self.check:
                child["UCM_STAGED_CANDIDATE"] = str(Path(self.staging.name) / self.result["artifacts"][name])
                self.check_handoff(row)
                # Only the immediate predecessor can trigger a wait. A failed handoff must not
                # make every later case wait on the same stale observation.
                order = self.result["executionOrder"]
                if len(order) > 1:
                    previous = order[-2]
                    release = self.result["cases"][previous].get("release", {})
                    handoff = ascend_devices.wait_for_hbm(row, release)
                    if handoff:
                        entry["hbmHandoff"] = dict(previousCase=previous, **handoff)
                assembly.refresh(self.folder, name, row, child, self.result)
                with services(self.folder, name, row, child, entry):
                    self.checkpoint()
                    rc = self.execute(name, row, cmd, child, self.folder, entry, False, self.catalog)
            else:
                rc = self.execute(name, row, cmd, child, self.folder, entry, True, self.catalog)
        except Exception as exc:
            service = entry.get("master", {})
            if entry.get("status") == "passed" or rc == 0:
                entry.update(status="incomplete", phase="master-release", workflowStatus="passed",
                             error=describe(exc))
                rc = 2
            elif entry.get("error") or entry.get("status") in ("failed", "workflow_error"):
                secondary(entry, "master-release" if service else "execution", describe(exc))
            else:
                entry.update(status="incomplete", error=describe(exc))
            if service.get("cleanupError") and entry.get("phase") != "master-release":
                secondary(entry, "master-release", service["cleanupError"])
            if isinstance(exc, host_paths.Problems):
                entry["issues"] = exc.issues
        if not self.check:
            try:
                run_dir = progress.identify(workspace.index(self.folder, name), self.result["mode"])
                rc = complete(name, row, entry, run_dir, rc)
            except Exception as exc:
                entry["progressWarning"] = describe(exc)
                if rc == 0:
                    rc = 2
                    entry.update(status="incomplete", phase="report-validation", error=describe(exc))
        if entry.get("master", {}).get("logError"):
            secondary(entry, "master-log", entry["master"]["logError"])
        entry.update(durationSeconds=round(time.monotonic() - started, 3), exitCode=rc)
        self.checkpoint()
        return rc


def run(folder, result, rows, available, catalog, check, staging, env, execute, mode):
    ready = selected_rows(rows, available, result, env)
    result["phase"] = "cases"
    runner = CaseRunner(folder, result, ready, available, catalog, check, staging, execute)
    runner.checkpoint()
    if ready:
        matrix.submit(ready, child_environment(env), runner=runner, mode=mode, on_invalid=runner.invalid)
    return aggregate(result, check)


def aggregate(result, check):
    enabled = set(result["enabledCases"])
    entries = result["cases"]
    codes = {entry.get("exitCode", 2) for entry in entries.values()}
    if not enabled or set(entries) != enabled or not codes <= {0, 1, 2, 3}:
        codes.add(2)
    code = next(c for c in (3, 2, 1, 0) if c in codes)
    status = {0: "ready" if check else "passed", 1: "failed", 2: "incomplete", 3: "workflow_error"}[code]
    result.update(status=status, caseStatus=status)
    return code
