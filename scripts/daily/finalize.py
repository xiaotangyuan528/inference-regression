"""Index the archived run and preserve the daily status even before CLI startup."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
import plans
from report_checks import resolved_profile, verify_assertions
from scenarios import report_phases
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
    "nightlyChecksums": "SHA256SUMS", "nightlyInstall": "runtime/nightly-install.json",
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

def validate_reports(steps):
    """Verify all producers, report paths and samples in the archived execution order."""
    profile = session / "case.json"
    case = plans.read(profile) if profile.is_file() else None
    frozen = os.environ.get("UCM_CASE_PLAN")
    if frozen and case is None:
        raise ValueError("Missing resolved case profile")
    if case is not None:
        expected = plans.read(Path(frozen)) if frozen else case
        if expected.get("id") != case.get("id") or expected.get("report_version") != case.get("report_version"):
            raise ValueError("Unexpected case or report version")
        case = resolved_profile(session, expected, case)
    if case is not None and "workflow" in case and "download" in steps:
        # verify_assertions validates the graph with the same action compiler as dispatch.
        if {x["id"] for x in case["workflow"]} != steps.keys():
            raise ValueError("Unexpected steps")
    else:
        # Legacy source builds and unnamed runs use the original fixed workflow.
        required = {"install", "start", "write", "restart", "readback"}
        required.update({"download"} if "download" in steps else {"source", "build"})
        if not required <= steps.keys():
            raise ValueError("Missing legacy steps")
    if case is not None:
        verify_assertions(output, case["id"], case)
        for task in report_phases(case):
            artifacts[task + "Evidence"] = str((output / task).relative_to(session))


status = result.get("status", "incomplete")
if code == 0:
    steps = result.get("steps", {})
    try:
        validate_reports(steps)
        valid = True
    except (KeyError, IndexError, TypeError, ValueError, OSError):
        valid = False
    if (status != "passed" or result.get("exitCode") != 0 or not valid
            or result.get("violations") or result.get("interrupted") or result.get("orchestratorError")
            or not isinstance(result.get("cleanup"), dict)
            or result["cleanup"].get("status") != "clean"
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
