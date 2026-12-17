"""Only expire completed successful sessions indexed by this batch entry."""
import json
from pathlib import Path
import re
import shutil
import time

from evidence import valid_session_name


def expire(root, days):
    if days < 1:
        raise ValueError("UCM_KEEP_DAYS must be positive")
    cutoff = time.time() - days * 86400
    for batch in root.glob("batch.*"):
        report = batch / "summary.json"
        if batch.is_symlink() or report.is_symlink() or not report.is_file():
            continue
        try:
            data = json.loads(report.read_text())
            if (data["batch"] != batch.name or data["mode"] not in ("script", "dsh") or data["status"] != "passed"
                    or data["exitCode"] != 0 or not 0 < data["finished"] < cutoff):
                continue
            notice = data.get("notification", {})
            if (not isinstance(data["cases"], dict) or data.get("serviceExitCode", 0) != 0
                    or not isinstance(notice, dict) or notice.get("state") in ("pending", "unknown")):
                continue
            for key, case in data["cases"].items():
                if not re.fullmatch("TC-[0-9]{2,6}", key):
                    continue
                index = batch / key
                if index.is_symlink() or not index.is_file() or index.read_text().strip() != case["session"]:
                    continue
                path = Path(case["session"])
                if (path.parent != root or path.is_symlink() or not path.is_dir() or path.is_mount()
                        or not valid_session_name(path.name, data["mode"])
                        or (data["mode"] == "script" and (path / "mode").read_text().strip() != "script")
                        or path.stat().st_mtime >= cutoff or case["status"] != "passed"
                        or (path / "run-id").read_text().strip() != case["runId"]
                        or (path / "exit-code").read_text().strip() != "0"):
                    continue
                shutil.rmtree(path)
        except (OSError, KeyError, ValueError, TypeError) as exc:
            print("Retention skipped", batch.name, type(exc).__name__)
