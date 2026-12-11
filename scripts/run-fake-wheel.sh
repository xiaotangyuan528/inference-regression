#!/usr/bin/env bash
set -euo pipefail
umask 077

repo=$(cd "$(dirname "$0")/.." && pwd)
: "${UCM_TEST_NPU:?Set UCM_TEST_NPU to an allocated idle NPU}"
export UCM_TEST_NPU
export UCM_MODEL=${UCM_MODEL:-/models/Qwen2.5-0.5B-Instruct}
test -s "$UCM_MODEL/config.json"
test "$(uname -m)" = aarch64
for tool in python curl sha256sum; do command -v "$tool" >/dev/null; done
if ! command -v node >/dev/null; then
  export HARNESS_TOOLS_ROOT=${HARNESS_TOOLS_ROOT:-/workspace/.dsh-tools}
  if [ ! -s "$HARNESS_TOOLS_ROOT/env.sh" ]; then
    bash "$repo/scripts/restore-daily-tools.sh"
  fi
  source "$HARNESS_TOOLS_ROOT/env.sh"
fi
command -v node >/dev/null

export PYTHONNOUSERSITE=1
if [ -n "${UCM_REUSE_BUILD_DIR:-}" ]; then
  job=$(cd "$UCM_REUSE_BUILD_DIR" && pwd)
  test -s "$job/ucm-commit.txt"
  test -s "$job/wheel.sha256"
  printf 'REUSE_WHEEL_RUN=%s\n' "$job"
else
  mkdir -p "$repo/runs"
  job=$(mktemp -d "$repo/runs/fake-wheel.XXXXXXXX")
  printf 'WHEEL_RUN=%s\n' "$job"
  src="$job/source"
  ref=${UCM_BUILD_REF:-4f912dd8cfd197fe43834daea16f509b4707dd86}
  url=${UCM_GIT_URL:-https://github.com/ModelEngine-Group/unified-cache-management.git}
  git init -q "$src"
  git -C "$src" fetch --depth 1 "$url" "$ref"
  git -C "$src" checkout --detach FETCH_HEAD
  git -C "$src" rev-parse HEAD > "$job/ucm-commit.txt"
  
  export PLATFORM=ascend ENABLE_SPARSE=false
  export BUILD_UCM_ASU=1 BUILD_KV_CLIENT_PROVIDER_AIV=0 BUILD_KV_CLIENT_PROVIDER_AICPU=0
  printf '%s\n' 'PLATFORM=ascend' 'BUILD_UCM_ASU=1' 'FAKE=CMake default' 'AIV=OFF' 'AICPU=OFF' > "$job/build-options.txt"
  python -m venv --system-site-packages "$job/build-env"
  builder="$job/build-env/bin/python"
  "$builder" -m pip install build wheel 'setuptools>=64'
  (cd "$src" && "$builder" -m build --no-isolation --wheel --outdir "$job/dist") 2>&1 | tee "$job/build.log"
fi

wheels=("$job"/dist/*.whl)
test "${#wheels[@]}" -eq 1
wheel=${wheels[0]}
test -s "$wheel"
if [ -n "${UCM_REUSE_BUILD_DIR:-}" ]; then
  sha256sum "$wheel" | cmp -s - "$job/wheel.sha256" || {
    echo 'Wheel path or SHA256 differs from the original build record' >&2
    exit 2
  }
else
  sha256sum "$wheel" | tee "$job/wheel.sha256"
fi
python - "$wheel" <<'PY'
import sys
from pathlib import PurePosixPath
from zipfile import ZipFile

with ZipFile(sys.argv[1]) as archive:
    names = {PurePosixPath(name).name for name in archive.namelist()}
missing = {"libasustore.so", "libkv_client.so", "libkv_transport.so"} - names
if missing:
    raise SystemExit("Missing Wheel libraries: " + ", ".join(sorted(missing)))
PY

check=$(mktemp -d "$job/verify.XXXXXXXX")
printf 'WHEEL_VERIFY_RUN=%s\n' "$check"
cd "$check"
python -m venv --system-site-packages "$check/runtime-env"
source "$check/runtime-env/bin/activate"
python -m pip install --ignore-installed --no-deps "$wheel" 'wrapt==1.17.2'
# Prefer the installed Wheel while keeping the image's CANN Python paths.
site=$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
export PYTHONPATH="$site${PYTHONPATH:+:$PYTHONPATH}"
python - <<'PY' | tee "$check/install-check.log"
import sys
from pathlib import Path
import ucm
import vllm
import yaml
from acl.rt import memcpy

print("ACL_IMPORT_OK")

location = Path(ucm.__file__).resolve()
if not location.is_relative_to(Path(sys.prefix).resolve()):
    raise SystemExit("UCM came from outside the Wheel environment: " + str(location))
print("UCM_FROM_WHEEL=" + str(location))
PY

mkdir "$check/bin"
cat > "$check/bin/vllm" <<'CLI'
#!/usr/bin/env bash
exec python -c 'from vllm.entrypoints.cli.main import main; main()' "$@"
CLI
chmod +x "$check/bin/vllm"
export PATH="$check/bin:$PATH"
export UCM_SOURCE_DIR="$check" UCM_SOURCE_CONFIG="$check/fake.yaml"
export UCM_BUILD_COMMIT_FILE="$job/ucm-commit.txt"
export UCM_TEST_PORT=${UCM_TEST_PORT:-18081}
cat > "$UCM_SOURCE_CONFIG" <<'YAML'
ucm_connectors:
  - ucm_connector_name: UcmPipelineStore
    ucm_connector_config:
      store_pipeline: ASU
      asu_mode: client
      asu_client_id: ucm-wheel-fake
      asu_ids: [1]
      kv_ns_ids: [100]
      asu_trans_provider_backend: fake
      asu_fake_backend_complete_immediately: false
enable_event_sync: true
use_layerwise: false
persist_token_threshold: 0
YAML

runner="$repo/examples/existing-vllm/run-managed.sh"
launcher=$(python - "$runner" <<'PY'
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text()
original = 'git -C "$source_root" rev-parse HEAD > "$session/ucm-commit.txt"'
if text.count(original) != 1:
    raise SystemExit("Managed runner commit recording has changed")
print(text.replace(original, 'cp "$UCM_BUILD_COMMIT_FILE" "$session/ucm-commit.txt"'))
PY
)
bash -c "$launcher" "$runner" 2>&1 | tee "$check/validation.log"
printf 'WHEEL_VALIDATION_PASSED=%s\n' "$check"
