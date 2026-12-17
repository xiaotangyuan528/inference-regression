"""List unfinished daily sessions for the scheduler or operator (read-only)."""
import argparse
import json
from pathlib import Path


def pending(archive):
    for folder in sorted(archive.glob("batch.*")):
        if folder.is_symlink() or not folder.is_dir():
            continue
        try:
            data = json.loads((folder / "summary.json").read_text())
            if isinstance(data, dict) and data.get("batch") == folder.name and data.get("finished"):
                notice = data.get("notification")
                if isinstance(notice, dict) and notice.get("state") in ("pending", "unknown"):
                    yield {"batch": folder.name, "status": "notification-" + notice["state"]}
                continue
        except (OSError, ValueError):
            pass
        yield {"batch": folder.name, "status": "awaiting-finalization"}
    for marker in sorted(archive.glob("daily*/run-id")):
        session = marker.parent
        if (session / "daily-result.json").is_file() and (session / "exit-code").is_file():
            continue
        run_id = marker.read_text().strip()
        yield {"session": str(session), "runId": run_id, "status": "awaiting-finalization"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    if not args.archive.is_dir():
        parser.error("Archive directory not found")
    for item in pending(args.archive):
        print(json.dumps(item))
