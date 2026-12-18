"""Optional actions selected in a scenario. Run inside the per-case Docker container only."""
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from scenarios import report_phases


def health(port):
    client = HTTPConnection("127.0.0.1", int(port), timeout=10)
    try:
        client.request("GET", "/health")
        if client.getresponse().status != 200:
            raise ValueError("Engine is not ready")
    finally:
        client.close()


def verify(plan, output):
    """A reviewed local Python extension may add one verdict, never replace built-in evidence."""
    profile = json.loads(plan.read_bytes())
    script = plan.with_name("verify.py")
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    if digest != profile["verifier_sha256"]:
        raise ValueError("Verifier digest differs from the frozen plan")
    payload = {"case_id": profile["id"]}
    for phase in report_phases(profile):
        if phase == "verify":
            continue
        payload[phase] = {
            key: json.loads((output / phase / (key + ".json")).read_bytes())
            for key in ("request", "response-1", "observations", "io", "test-report")
        }
    # This is a trusted repository extension, not a sandbox for untrusted code.
    with tempfile.TemporaryDirectory() as work, tempfile.TemporaryFile() as result:
        job = subprocess.run([sys.executable, "-I", str(script.resolve())], cwd=work, env={},
                             input=json.dumps(payload).encode(), stdout=result, stderr=subprocess.DEVNULL,
                             timeout=30)
        if job.returncode or result.tell() > 32:
            raise ValueError("Verifier failed or returned excessive output")
        result.seek(0)
        passed = json.load(result)
    if type(passed) is not bool:
        raise ValueError("Verifier must emit a single JSON boolean")
    report = dict(case_id=profile["id"], checked=1, passed=int(passed), failed=int(not passed),
                  checks={"custom_assertion": passed}, verifierSha256=digest)
    dest = output / "verify"
    dest.mkdir(exist_ok=True)
    (dest / "test-report.json").write_text(json.dumps(report) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    try:
        if sys.argv[1] == "verify":
            sys.exit(verify(Path(os.environ["UCM_CASE_PLAN"]), Path(os.environ["RUN_OUTPUT"])))
        if sys.argv[1] not in ("health", "health_after_restart"):
            raise ValueError("Unknown case action")
        health(os.environ["UCM_TEST_PORT"])
    except (ValueError, OSError, KeyError, TypeError, HTTPException, subprocess.SubprocessError) as exc:
        print("Incomplete case action:", type(exc).__name__, file=sys.stderr)
        sys.exit(2)
