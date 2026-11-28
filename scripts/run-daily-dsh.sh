#!/usr/bin/env bash
set -euo pipefail
umask 077
repo=$(cd "$(dirname "$0")/.." && pwd)

if [[ -n ${RUN_OUTPUT:-} && -n ${RUN_ID:-} && $# -gt 0 ]]; then
  job="$RUN_OUTPUT"
  check="$job/runtime"
  case "$1" in
    source)
      url=${UCM_GIT_URL:-https://github.com/ModelEngine-Group/unified-cache-management.git}
      ref=${UCM_DAILY_SOURCE_REF:-refs/heads/develop}
      export GIT_TERMINAL_PROMPT=0
      resolved=$(timeout 60 git ls-remote --exit-code "$url" "$ref")
      read -r sha actual_ref <<< "$resolved"
      [[ $sha =~ ^[a-f0-9]{40}$ && $actual_ref == "$ref" ]]
      git init -q "$job/source"
      git -C "$job/source" fetch --depth 1 "$url" "$sha"
      git -C "$job/source" checkout --detach "$sha"
      printf '%s\n' "$sha" | tee "$job/ucm-commit.txt"
      ;;
    build)
      src="$job/source"
      test "$(git -C "$src" rev-parse HEAD)" = "$(cat "$job/ucm-commit.txt")"
  export PLATFORM=ascend ENABLE_SPARSE=false
  export BUILD_UCM_ASU=1 BUILD_KV_CLIENT_PROVIDER_AIV=0 BUILD_KV_CLIENT_PROVIDER_AICPU=0
  printf '%s\n' 'PLATFORM=ascend' 'BUILD_UCM_ASU=1' 'FAKE=CMake default' 'AIV=OFF' 'AICPU=OFF' > "$job/build-options.txt"
  python -m venv --system-site-packages "$job/build-env"
  builder="$job/build-env/bin/python"
  "$builder" -m pip install build wheel 'setuptools>=64'
  (cd "$src" && "$builder" -m build --no-isolation --wheel --outdir "$job/dist") 2>&1 | tee "$job/build.log"

      shopt -s nullglob
      wheels=("$job"/dist/*.whl)
      test "${#wheels[@]}" -eq 1
      wheel=${wheels[0]}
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


      (cd "$job" && sha256sum "dist/${wheel##*/}") | tee "$job/wheel.sha256"
      ;;
    install)
      (cd "$job" && sha256sum -c wheel.sha256)
      shopt -s nullglob
      wheels=("$job"/dist/*.whl)
      test "${#wheels[@]}" -eq 1
      wheel=${wheels[0]}
      mkdir "$check"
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
exec python -P -c 'from vllm.entrypoints.cli.main import main; main()' "$@"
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


      ;;
    start|write|restart|readback)
      (cd "$job" && sha256sum -c wheel.sha256)
      source "$check/runtime-env/bin/activate"
      site=$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
      export PYTHONPATH="$site${PYTHONPATH:+:$PYTHONPATH}"
      export PATH="$check/bin:$PATH"
      export UCM_SOURCE_DIR="$job/source" UCM_SOURCE_CONFIG="$check/fake.yaml"
      exec bash "$repo/examples/existing-vllm/managed-task.sh" "$@"
      ;;
    cleanup)
      exec bash "$repo/examples/existing-vllm/managed-task.sh" "$@"
      ;;
    *) exit 64 ;;
  esac
  exit
fi

: "${UCM_TEST_NPU:?Set UCM_TEST_NPU to an allocated idle NPU}"
: "${UCM_DSH_API_KEY:?Set UCM_DSH_API_KEY}"
: "${UCM_DSH_UPSTREAM:?Set UCM_DSH_UPSTREAM}"
: "${UCM_DSH_MODEL:?Set UCM_DSH_MODEL}"
test "$(uname -m)" = aarch64
for tool in node python git timeout curl sha256sum flock setsid; do command -v "$tool" >/dev/null; done
command -v "${UCM_DSH_BIN:-dsh}" >/dev/null
export UCM_MODEL=${UCM_MODEL:-/models/Qwen2.5-0.5B-Instruct}
export UCM_TEST_PORT=${UCM_TEST_PORT:-18081}
export PYTHONNOUSERSITE=1
test -s "$UCM_MODEL/config.json"
unset UCM_DSH_DRIVER UCM_DSH_SCENARIO REGRESSION_ADAPTER REGRESSION_RUNS_DIR
archive=${UCM_DAILY_ARCHIVE:-/workspace-genet/ucm-daily}
mkdir -p "$archive/locks"
archive=$(cd "$archive" && pwd)
resource=${UCM_RESOURCE_KEY:-"$(hostname)-npu-$UCM_TEST_NPU"}
[[ $resource =~ ^[a-zA-Z0-9_.-]+$ ]]
session=$(mktemp -d "$archive/daily-dsh.XXXXXXXX")
printf 'DAILY_DSH_RUN=%s\n' "$session"
trap 'rc=$?; printf "%s\n" "$rc" > "$session/exit-code"' EXIT
exec 9>"$archive/locks/$resource.lock"
flock -n 9 || { echo "Resource already in use: $resource"; exit 2; }
git -C "$repo" rev-parse HEAD > "$session/framework-commit.txt"
export UCM_WORKFLOW_CONFIG="$session/config.json"
node --input-type=module - "$repo" "$session" "$resource" <<'JS'
import fs from 'node:fs';
import path from 'node:path';
const [repo, session, resource] = process.argv.slice(2);
const managed = JSON.parse(fs.readFileSync(path.join(repo, 'examples/existing-vllm/managed-workflow.json')));
const preparation = ['source', 'build', 'install'].map((id, index, ids) => ({
  id, needs: index ? [ids[index - 1]] : [], reports: [],
}));
managed.find(step => step.id === 'start').needs = ['install'];
const workflow = path.join(session, 'workflow.json');
fs.writeFileSync(workflow, JSON.stringify([...preparation, ...managed], null, 2));
const task = path.join(repo, 'scripts/run-daily-dsh.sh');
fs.writeFileSync(process.env.UCM_WORKFLOW_CONFIG, JSON.stringify({
  adapter: 'process', taskShell: 'bash', taskScript: task, cleanupScript: task,
  taskCwd: repo, runsDir: session, workflow, resourceKey: resource, timeoutMs: 3600000,
}, null, 2));
JS
node "$repo/examples/existing-vllm/run-dsh.mjs" 2>&1 | tee "$session/launch.log"
