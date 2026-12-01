"""Deliver a daily failure independently of the orchestrator; replay by session path."""
import fcntl
import json
import subprocess
import sys
from pathlib import Path

session = Path(sys.argv[1])
code = (session / "exit-code").read_text().strip()
if code == "0":
    raise SystemExit(0)
receipt = session / "notification.json"

def record(state):
    tmp = receipt.with_suffix(".tmp")
    tmp.write_text(json.dumps({"state": state}) + "\n")
    tmp.replace(receipt)

with (session / "notification.lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    if receipt.exists():
        state = json.loads(receipt.read_text())["state"]
        if state == "confirmed":
            print("小鲁班接口确认发送成功")
            raise SystemExit(0)
        if state in {"sending", "unknown"} and "--retry-unknown" not in sys.argv[2:]:
            raise SystemExit("送达状态待核对；确认需要补发后使用 --retry-unknown")
    record("sending")
    try:
        rc = subprocess.run([sys.executable, str(Path(__file__).with_name("xiaoluban.py")),
                             str(session), code], timeout=20).returncode
    except subprocess.TimeoutExpired:
        rc = 1
    record("confirmed" if rc == 0 else "unknown")
    raise SystemExit(rc)
