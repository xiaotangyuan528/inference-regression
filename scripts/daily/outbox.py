"""Dry delivery for integration tests, never an external receipt."""
import json
from pathlib import Path
import sys

from notification_message import render

folder = Path(sys.argv[1])
path = folder / "outbox.json"
tmp = path.with_suffix(".tmp")
tmp.write_text(json.dumps({"id": folder.name, "message": render(folder, sys.argv[2])},
                          ensure_ascii=False) + "\n", encoding="utf-8")
tmp.replace(path)
