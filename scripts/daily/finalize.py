"""Index the archived run and preserve the daily status even before CLI startup."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
from criteria import phases, valid_report
import progress

session = Path(sys.argv[1])
code = int(sys.argv[2])
phase = sys.argv[3]
run_id = (session / "run-id").read_text().strip()
mode = (session / "mode").read_text().strip()
run = session / run_id
report = run / "result.json"
result = {}
if report.exists():
    try:
        result = json.loads(report.read_text())
    except (OSError, ValueError):
        result = {}
    if (not isinstance(result, dict) or result.get("runId") != run_id
            or not isinstance(result.get("steps"), dict)):
        result = {}
    for name, step in result.get("steps", {}).items():
        if isinstance(step, dict) and step.get("state") in {"failed", "incomplete"}:
            phase = name
            break

output = run / "output"
artifacts = {}
for key, relative in {
    "commit": "ucm-commit.txt", "wheelChecksum": "wheel.sha256",
    "pluginManifest": "mooncake-result.json", "pluginChecksum": "mooncake.sha256",
    "pluginFiles": "runtime/plugin-files.json", "pluginIdentity": "plugin.sha256",
    ("pluginDirectory" if (output / "mooncake-result.json").exists() else "wheelDirectory"): "dist", "wheelManifest": "wheel-result.json", "buildOptions": "build-options.txt",
    "installCheck": "runtime/install-check.log", "writeEvidence": "write",
    "readbackEvidence": "readback"
}.items():
    if (output / relative).exists():
        artifacts[key] = str((output / relative).relative_to(session))

for key, name in {"caseProfile": "case.json", "physicalNpus": "physical-npus.txt", "imageId": "image-id.txt"}.items():
    if (session / name).is_file():
        artifacts[key] = name

# The old script-mode entry exposed these files at the session root.
if mode == "script":
    for name, relative in {
        "ucm-commit.txt": "ucm-commit.txt", "build-options.txt": "build-options.txt",
        "build.log": "build.log", "wheel.sha256": "wheel.sha256", "dist": "dist",
        "install-check.log": "runtime/install-check.log",
        "write-engine.log": "write-engine.log", "readback-engine.log": "readback-engine.log"
    }.items():
        target = output / relative
        link = session / name
        if target.exists() and not link.is_symlink() and not link.exists():
            link.symlink_to(target.relative_to(session))
    if result:
        (session / "test-run-ids.txt").write_text(run_id + "\n")

def valid_case_reports():
    profile = session / "case.json"
    if not profile.exists():
        return True  # Legacy unnamed run.
    try:
        case = json.loads(profile.read_text())
        case_id = case["id"]
        for task in phases(case):
            data = json.loads((output / task / "test-report.json").read_text())
            if not valid_report(data, case_id, task, case):
                return False
        return True
    except (KeyError, OSError, TypeError, ValueError):
        return False


status = result.get("status", "incomplete")
if code == 0:
    steps = result.get("steps", {})
    # Named daily cases are bound to their exact frozen graph, including optional actions.
    required = {"install", "start", "write", "restart", "readback"}
    required.update({"download"} if "download" in steps else {"source", "build"})
    if (session / "case.json").is_file() and "download" in steps:
        try:
            spec = json.loads((session / "case.json").read_text())
            if "workflow" in spec:
                from scenarios import workflow
                ids = [x["id"] for x in spec["workflow"]]
                if workflow(ids[2:]) != spec["workflow"] or set(ids) != set(steps):
                    raise ValueError("Unexpected steps")
                required = set(ids)
        except (KeyError, TypeError, ValueError, OSError):
            required.add("invalid-case-plan")
    if (status != "passed" or result.get("exitCode") != 0 or not required <= steps.keys()
            or result.get("violations") or result.get("interrupted") or result.get("orchestratorError")
            or not isinstance(result.get("cleanup"), dict)
            or result["cleanup"].get("status") != "clean" or not valid_case_reports()
            or not all(isinstance(step, dict) and step.get("state") == "succeeded"
                       for step in steps.values())):
        code, status, phase = 2, "incomplete", "report-validation"
if status == "passed" and code != 0:
    status = "incomplete"

record = dict(runId=run_id, mode=mode, phase=phase, exitCode=code,
              status=status, cleanup=result.get("cleanup"),
              result=str(report.relative_to(session)) if report.exists() else None,
              artifacts=artifacts, handoffs=str((output / "handoffs").relative_to(session))
              if (output / "handoffs").is_dir() else None)
record.update(progress.details(run, phase, result.get("steps", {})))
temporary = session / "daily-result.tmp"
temporary.write_text(json.dumps(record, indent=2) + "\n")
temporary.replace(session / "daily-result.json")
(session / "final-phase.txt").write_text(phase + "\n")
if code != int(sys.argv[2]):
    raise SystemExit(code)
