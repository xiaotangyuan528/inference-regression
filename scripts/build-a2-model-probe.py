"""Build the A2 host diagnostic as a deterministic, dependency-free zipapp."""
import argparse
import hashlib
from pathlib import Path
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
FILES = [
    "scripts/daily/a2_model_probe.py", "scripts/daily/a2_weights.py",
    "scripts/daily/a2_glm52_reference.py", "tasks/daily/cache_evidence.py", "tasks/daily/case_probe.py",
    "scripts/daily/toolchain.py", "scripts/daily/toolchain.json", "scripts/daily/fixed-tools.sh",
    "scripts/daily/host_paths.py", "scripts/daily/workspace.py", "scripts/daily/site_layout.py", "scripts/daily/notification_channels.py", "scripts/daily/preflight.py", "scripts/daily/ascend_devices.py", "scripts/daily/images.py", "scripts/daily/matrix.py",
    "tasks/daily/artifact_specs.py", "tasks/daily/engine_adapters.py", "tasks/daily/connector_adapters.py", "tasks/daily/scenarios.py",
    "tasks/daily/ascend_checkpoint.py", "tasks/daily/checkpoints.py", "tasks/daily/runtime_limits.py",
    "tasks/daily/safetensor_files.py",
    "tasks/daily/reference_data.py", "tasks/daily/assignment.py", "tasks/daily/plans.py", "tasks/daily/case_config.py", "tasks/daily/criteria.py", "tasks/daily/npu_policy.py",
]
ENTRY = """import runpy, sys
sys.path.insert(0, sys.argv[0] + '/scripts/daily')
runpy.run_module('a2_model_probe', run_name='__main__')
"""


def build(target):
    target.parent.mkdir(parents=True, exist_ok=True)

    def add(app, name, source):
        info = ZipInfo(name)
        info.create_system = 3  # Fixed Unix metadata regardless of the packaging host.
        info.external_attr = 0o100644 << 16
        app.writestr(info, source)

    with ZipFile(target, "w") as app:
        add(app, "__main__.py", ENTRY)
        for name in FILES:
            add(app, name, (ROOT / name).read_text(encoding="utf-8"))
    print(hashlib.sha256(target.read_bytes()).hexdigest(), target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "runs/a2-model-probe.pyz")
    build(parser.parse_args().output)
