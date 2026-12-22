"""Deliver a daily failure independently of the orchestrator; replay by session path."""
import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path

import notification_channels as channels

if os.environ.get(channels.POLICY) == "off":
    raise SystemExit(0)
adapter = channels.channel(os.environ)
key = channels.name(os.environ)
session = Path(sys.argv[1])
code = (session / "exit-code").read_text().strip()
receipt = session / "notification.json"


def record(state):
    tmp = receipt.with_suffix(".tmp")
    data = {"state": state}
    if key != channels.DEFAULT:
        data["channel"] = key
    tmp.write_text(json.dumps(data) + "\n")
    tmp.replace(receipt)


with (session / "notification.lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    if receipt.exists():
        saved = json.loads(receipt.read_text())
        if saved.get("channel", channels.DEFAULT) != key:
            raise SystemExit("通知渠道已变更，请先核对原有回执")
        state = saved["state"]
        if state == adapter.delivered:
            print("已有回执", state)
            raise SystemExit(0)
        if state in {"sending", "unknown"} and "--retry-unknown" not in sys.argv[2:]:
            raise SystemExit("送达状态待核对；确认需要补发后使用 --retry-unknown")
    record("sending")
    try:
        rc = subprocess.run([sys.executable, str(Path(__file__).with_name(adapter.script)),
                             str(session), code], env=channels.environment(os.environ), timeout=20).returncode
    except subprocess.TimeoutExpired:
        rc = 1
    record(adapter.delivered if rc == 0 else "unknown")
    raise SystemExit(rc)
