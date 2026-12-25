"""List unfinished daily sessions for the scheduler or operator (read-only)."""
if __package__:
    from . import workspace
else:
    import workspace

import argparse
import json
from pathlib import Path


def sessions(archive, batches):
    for root in workspace.roots(archive):
        yield from root.glob("daily*/run-id")
    for folder in batches:
        if not workspace.dated(folder):
            continue
        for case in folder.iterdir():
            if workspace.CASE.fullmatch(case.name) and workspace.safe(case / "work"):
                yield from (case / "work").glob("daily*/run-id")


def pending(archive):
    batches = sorted(workspace.folders(archive))
    for folder in batches:
        if not workspace.safe(folder / "summary.json"):
            continue
        try:
            data = json.loads((folder / "summary.json").read_text())
            if isinstance(data, dict) and data.get("batch") == workspace.batch_id(folder) and data.get("finished"):
                notice = data.get("notification")
                if isinstance(notice, dict) and notice.get("state") in ("pending", "unknown"):
                    yield {"batch": workspace.batch_id(folder), "status": "notification-" + notice["state"]}
                continue
        except (OSError, ValueError):
            pass
        yield {"batch": workspace.batch_id(folder), "status": "awaiting-finalization"}
    for marker in sorted(sessions(archive, batches)):
        if not workspace.safe(marker) or not marker.is_file():
            continue
        session = marker.parent
        if (session / "daily-result.json").is_file() and (session / "exit-code").is_file():
            continue
        try:
            run_id = marker.read_text().strip()
        except (ValueError, OSError):
            run_id = ""
        yield {"session": str(session), "runId": run_id, "status": "awaiting-finalization"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    if not args.archive.is_dir():
        parser.error("Archive directory not found")
    for item in pending(args.archive):
        print(json.dumps(item))
