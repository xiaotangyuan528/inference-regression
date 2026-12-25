"""Only expire completed successful sessions indexed by this batch entry."""
from collections import Counter

import workspace
import execution_archive
import json
from pathlib import Path
import re
import shutil
import time

from evidence import valid_session_name


def mounted_below(path):
    # Skip bind mounts too, even on the same filesystem.
    import os
    def failed(exc):
        raise exc

    mounts = Path("/proc/self/mountinfo")
    if mounts.is_file():
        for line in mounts.read_text().splitlines():
            mount = Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4]))
            if mount == path or path in mount.parents:
                return True
        return False
    for current, directories, _ in os.walk(path, onerror=failed):
        if any((Path(current) / item).is_mount() for item in directories):
            return True
    return False


def expire(root, days):
    if days < 1:
        raise ValueError("UCM_KEEP_DAYS must be positive")
    cutoff = time.time() - days * 86400
    batches = list(workspace.folders(root))
    counts = Counter(workspace.batch_id(folder) for folder in batches)
    for batch in batches:
        if counts[workspace.batch_id(batch)] != 1:
            continue
        report = batch / "summary.json"
        if batch.is_symlink() or report.is_symlink() or not report.is_file():
            continue
        try:
            data = json.loads(report.read_text())
            if (data["batch"] != workspace.batch_id(batch) or data["mode"] not in ("script", "dsh") or data["status"] != "passed"
                    or type(data["exitCode"]) is not int or data["exitCode"] != 0
                    or type(data["finished"]) not in (int, float) or not 0 < data["finished"] < cutoff):
                continue
            notice = data.get("notification", {})
            if (not isinstance(data["cases"], dict) or data.get("serviceExitCode", 0) != 0
                    or not isinstance(notice, dict) or notice.get("state") in ("pending", "unknown")):
                continue
            if workspace.dated(batch) and (data.get("archiveVersion") != 3
                                            or execution_archive.verify(batch, data) != "verified"):
                continue
            for key, case in data["cases"].items():
                try:
                    if removable(batch, data, notice, key, case, cutoff):
                        shutil.rmtree(Path(case["session"]))
                except (OSError, KeyError, ValueError, TypeError, AttributeError, IndexError) as exc:
                    print("Retention skipped", workspace.batch_id(batch), key, type(exc).__name__)
        except (OSError, KeyError, ValueError, TypeError, AttributeError, RecursionError) as exc:
            print("Retention skipped", workspace.batch_id(batch), type(exc).__name__)


def removable(batch, data, notice, key, case, cutoff):
    if not re.fullmatch("TC-[0-9]{2,6}", key):
        return False
    index = workspace.index(batch, key)
    if not workspace.safe(index) or not index.is_file() or index.read_text().strip() != case["session"]:
        return False
    path = Path(case["session"])
    if (not workspace.owns(index, path) or not path.is_dir() or path.is_mount()
            or any((path / field).is_symlink() for field in ("mode", "run-id", "exit-code"))
            or not valid_session_name(path.name, data["mode"])
            or (data["mode"] == "script" and (path / "mode").read_text().strip() != "script")
            or path.stat().st_mtime >= cutoff or case["status"] != "passed"
            or (path / "run-id").read_text().strip() != case["runId"]
            or (path / "exit-code").read_text().strip() != "0"):
        return False
    if workspace.dated(batch):
        # New batches have explicit recovery, delivery and resource receipts.
        if (data.get("archiveStatus") != "written" or data.get("serviceExitCode") != 0
                or notice.get("state") not in ("disabled", "not-required", "confirmed", "recorded")
                or case.get("release", {}).get("status") != "observed"
                or case.get("release", {}).get("containerRemoved") is not True
                or ("master" in case and case["master"].get("removed") is not True)):
            return False
    return not mounted_below(path)
