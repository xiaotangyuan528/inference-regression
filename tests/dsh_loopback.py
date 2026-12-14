"""Optional Linux smoke test with the installed DSH CLI and a local mock model."""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/daily"))
from evidence import verify_decisions

ROOT = Path(__file__).resolve().parents[1]


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.headers.get("x-api-key") != "local-fixture" or self.path.split("?")[0] != "/v1/messages":
            self.send_error(403)
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        text = json.dumps(body["messages"], ensure_ascii=False).replace("\\", "")
        runnable = re.findall(r'"runnable":(\[[^\]]*\])', text)
        ready = json.loads(runnable[-1]) if runnable else []
        action = {"action": "run", "step": ready[0]} if ready else {"action": "finish"}
        message = dict(id="msg_loopback", type="message", role="assistant", model=body["model"],
                       stop_reason=None, stop_sequence=None, content=[], usage=dict(input_tokens=5, output_tokens=0))
        events = [
            dict(type="message_start", message=message),
            dict(type="content_block_start", index=0, content_block=dict(type="text", text="")),
            dict(type="content_block_delta", index=0, delta=dict(type="text_delta", text=json.dumps(action))),
            dict(type="content_block_stop", index=0),
            dict(type="message_delta", delta=dict(stop_reason="end_turn", stop_sequence=None),
                 usage=dict(output_tokens=5)),
            dict(type="message_stop"),
        ]
        # The gateway must discard a truncated stream and retry before DSH sees it.
        if self.server.truncate:
            events.pop()
            self.server.truncate = False
        data = "".join("data: " + json.dumps(e) + "\n\n" for e in events).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def smoke(root, port):
    run_id = str(uuid.uuid4())
    task = root / "task.py"
    task.write_text("""
import json, os, sys
from pathlib import Path
assert "UCM_DSH_API_KEY" not in os.environ
if sys.argv[1] in ("write", "readback"):
    p = Path(os.environ["RUN_OUTPUT"]) / sys.argv[1]
    p.mkdir()
    (p / "test-report.json").write_text(json.dumps(dict(checked=1, passed=1, failed=0)))
""")
    config = root / "config.json"
    config.write_text(json.dumps(dict(runId=run_id, runsDir=str(root), adapter="process",
                      taskScript=str(task), taskShell=sys.executable, resourceKey="loopback",
                      workflow=str(ROOT / "workflows/daily-wheel.json"))))
    env = dict(PATH=os.environ["PATH"], HOME=str(root), DSH_HOME=str(root / "dsh"),
               UCM_DSH_API_KEY="local-fixture", UCM_DSH_UPSTREAM=f"http://127.0.0.1:{port}/v1/messages",
               UCM_DSH_MODEL="fixture", UCM_WORKFLOW_CONFIG=str(config), UCM_DSH_EVIDENCE_ROOT=str(root))
    result = subprocess.run(["node", "examples/existing-vllm/run-dsh.mjs"], cwd=ROOT, env=env, timeout=150)
    run = root / run_id
    if result.returncode:
        for path in sorted(run.glob("decision-*.log")):
            print(path.name, path.read_text()[-1500:])
        raise RuntimeError("DSH loopback failed")
    events = [json.loads(line) for line in next(root.glob("dsh-gateway.*/proxy.jsonl")).read_text().splitlines()]
    if not any(e.get("incomplete") and e.get("retry") and e["forwardedBytes"] == 0 for e in events):
        raise RuntimeError("Did not observe truncated-stream retry")
    print("DSH_LOOPBACK_OK", verify_decisions(run), "decisions,", len(events), "gateway responses")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
        server.truncate = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            smoke(Path(folder), server.server_port)
        finally:
            server.shutdown()
