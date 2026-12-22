"""Optional Linux smoke test with the installed DSH CLI and a local mock model."""
import json
import os
import re
import shutil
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
sys.path.insert(0, str(ROOT / "tasks/daily"))
import plans
from criteria import valid_report


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()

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


def extension(root):
    """Add one test under a temporary suite, leaving all shared modules and defaults alone."""
    cases = root / "testcases"
    shutil.copytree(plans.CASES, cases, ignore=shutil.ignore_patterns("TC-06"))
    suite = cases / "kvclient"
    other = suite / "TC-06"
    shutil.copytree(suite / "TC-02", other)
    case = plans.read(other / "case.yaml")
    case.update(id="TC-06", scenario="two_health_checks", verifier="verify.py", dataset="local")
    (other / "case.yaml").write_text(json.dumps(case))
    shutil.copy(cases / "common/datasets/workshop.json", other / "data.json")
    (other / "verify.py").write_text(
        "import json,sys\np=json.load(sys.stdin)\n"
        "print(json.dumps(p['write']['request'] == p['readback']['request'] == p['readback_2']['request']))\n")
    selection = plans.read(suite / "suite.yaml")
    selection["enabled_cases"] = ["TC-06"]
    (suite / "suite.yaml").write_text(json.dumps(selection))
    scenarios = cases / "common/scenarios"
    flow = plans.read(scenarios / "cache_restart_readback.yaml")
    flow["steps"] = ["start", "health", "write", "restart", "health_after_restart", "readback", "restart", "readback"]
    (scenarios / "two_health_checks.yaml").write_text(json.dumps(flow))
    cfg = plans.site_config({"version": 2, "test_root": str(cases)})
    profile = cfg["cases"]["TC-06"]["profile"]
    plans.stage(root / "frozen", cfg, "TC-06", profile)
    return profile


def smoke(root, port, extended=False):
    root.mkdir(exist_ok=True)
    profile = extension(root) if extended else plans.definition("TC-02")
    flow = root / "workflow.json"
    flow.write_text(json.dumps(profile["workflow"]))
    run_id = str(uuid.uuid4())
    task = root / "task.py"
    task.write_text("""
import json, os, sys
from pathlib import Path
assert "UCM_DSH_API_KEY" not in os.environ
if sys.argv[1] in ("health", "health_after_restart", "verify"):
    os.execv(sys.executable, [sys.executable, os.environ["CHECK_SCRIPT"], sys.argv[1]])
if sys.argv[1] in ("write", "readback", "readback_2"):
    p = Path(os.environ["RUN_OUTPUT"]) / sys.argv[1]
    p.mkdir()
    for key in ("request", "response-1", "observations", "io"):
        (p / (key + ".json")).write_text("{}")
    (p / "test-report.json").write_text(json.dumps(dict(checked=1, passed=1, failed=0)))
""")
    config = root / "config.json"
    config.write_text(json.dumps(dict(runId=run_id, runsDir=str(root), adapter="process",
                      taskScript=str(task), taskShell=sys.executable, resourceKey="loopback",
                      workflow=str(flow))))
    env = dict(PATH=os.environ["PATH"], HOME=str(root), DSH_HOME=str(root / "dsh"),
               UCM_DSH_API_KEY="local-fixture", UCM_DSH_UPSTREAM=f"http://127.0.0.1:{port}/v1/messages",
               UCM_DSH_MODEL="fixture", UCM_WORKFLOW_CONFIG=str(config), UCM_DSH_EVIDENCE_ROOT=str(root))
    if extended:
        env.update(UCM_CASE_PLAN=str(root / "frozen/case.json"), UCM_TEST_PORT=str(port),
                   CHECK_SCRIPT=str(ROOT / "tasks/daily/inspect_case.py"))
    if extended:
        script_id = str(uuid.uuid4())
        script = root / "script.json"
        script.write_text(json.dumps(dict(plans.read(config), runId=script_id)))
        script_env = {k: v for k, v in env.items() if not k.startswith(("UCM_DSH_", "DSH_"))}
        subprocess.run(["node", "cli.mjs", "run", "script", "success", "--config", str(script)],
                       cwd=ROOT, env=script_env, check=True, timeout=30)
        verify_decisions(root / script_id, profile["workflow"], mode="script")
        print("SCRIPT_LOOPBACK_OK", len(profile["workflow"]), "steps", profile["id"], flush=True)
    result = subprocess.run(["node", "scripts/daily/run-dsh.mjs"], cwd=ROOT, env=env, timeout=150)
    run = root / run_id
    if result.returncode:
        for path in sorted(run.glob("decision-*.log")):
            print(path.name, path.read_text()[-1500:])
        raise RuntimeError("DSH loopback failed")
    events = [json.loads(line) for line in next(root.glob("dsh-gateway.*/proxy.jsonl")).read_text().splitlines()]
    if not any(e.get("incomplete") and e.get("retry") and e["forwardedBytes"] == 0 for e in events):
        raise RuntimeError("Did not observe truncated-stream retry")
    count = verify_decisions(run, profile["workflow"])
    if extended:
        result = plans.read(run / "output/verify/test-report.json")
        if not valid_report(result, "TC-06", "verify", profile):
            raise RuntimeError("Invalid local verification evidence")
    print("DSH_LOOPBACK_OK", count, "decisions,", len(events), "gateway responses", profile["id"])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
        server.truncate = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            smoke(Path(folder) / "default", server.server_port)
            server.truncate = True
            smoke(Path(folder) / "extension", server.server_port, extended=True)
        finally:
            server.shutdown()
