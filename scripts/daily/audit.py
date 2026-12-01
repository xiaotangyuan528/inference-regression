"""List unfinished daily sessions for the scheduler or operator (read-only)."""
import argparse
import json
from pathlib import Path


def pending(archive):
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
