#!/usr/bin/env bash
set -euo pipefail
umask 077
repo=$(cd "$(dirname "$0")/.." && pwd)

if [[ -z ${UCM_PARENT_SESSION:-} ]]; then
  echo 'Use the A2 Docker host entry: bash scripts/run-a2-docker-daily.sh [dsh|script]' >&2
  exit 64
fi
# shellcheck source=scripts/daily/session.sh
source "$repo/scripts/daily/session.sh"
if [[ ${UCM_DAILY_INSECURE_DOWNLOADS:-0} == 1 ]]; then
  [[ $mode == script && -n ${UCM_DAILY_WHEEL_BASE:-} && ${UCM_DAILY_WHEEL_MANIFEST_SHA256:-} =~ ^[a-f0-9]{64}$ ]] || {
    echo 'Temporary TLS exception requires script mode, a candidate Release and its pinned manifest SHA-256' >&2
    exit 2
  }
fi
exec > >(tee "$session/launch.log") 2>&1
: "${UCM_TEST_NPU:?Set UCM_TEST_NPU to an allocated idle NPU}"
resource=${UCM_RESOURCE_KEY:-"$(hostname)-npu-${UCM_TEST_NPU//,/-}"}
[[ $resource =~ ^[a-zA-Z0-9_.-]+$ ]]
phase=lock
exec 9>"$archive/locks/$resource.lock"
flock -n 9 || { echo "Resource already in use: $resource"; exit 2; }
phase=preflight
test "$(uname -m)" = aarch64
for tool in node python git timeout curl sha256sum flock setsid; do command -v "$tool" >/dev/null; done

export UCM_MODEL=${UCM_MODEL:-/models/Qwen2.5-0.5B-Instruct}
export UCM_TEST_PORT=${UCM_TEST_PORT:-18081}
export PYTHONNOUSERSITE=1
test -s "$UCM_MODEL/config.json"
unset UCM_CASE_PROFILE UCM_ARTIFACT_KIND
if [[ -n ${UCM_DAILY_CASE:-} ]]; then
  export UCM_CASE_PROFILE="$session/case.json"
  python "$repo/tasks/daily/case_config.py" "$UCM_DAILY_CASE" "$UCM_MODEL" "$UCM_TEST_NPU" "$UCM_CASE_PROFILE"
  UCM_ARTIFACT_KIND=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["connector"])' "$UCM_CASE_PROFILE")
  export UCM_ARTIFACT_KIND
  if [[ $UCM_ARTIFACT_KIND == mooncake ]]; then
    [[ ${UCM_DAILY_SDK_SHA:-} =~ ^[0-9a-f]{40}$ && ${UCM_DAILY_MC_SHA:-} =~ ^[0-9a-f]{40}$ ]] || {
      echo 'Mooncake requires UCM_DAILY_SDK_SHA and UCM_DAILY_MC_SHA' >&2
      exit 2
    }
    : "${UCM_DAILY_MOONCAKE_BASE:?Provide Mooncake candidate release}"
    [[ ${UCM_DAILY_INSECURE_DOWNLOADS:-0} == 0 ]] || exit 2
  fi
  export UCM_DAILY_SOURCE_REF=${UCM_DAILY_SOURCE_REF:-refs/heads/main}
fi
unset UCM_DSH_DRIVER UCM_DSH_SCENARIO REGRESSION_ADAPTER REGRESSION_RUNS_DIR
git -C "$repo" rev-parse HEAD > "$session/framework-commit.txt"
export UCM_WORKFLOW_CONFIG="$session/config.json"
node --input-type=module - "$repo" "$session" "$resource" <<'JS'
import fs from 'node:fs';
import path from 'node:path';
const [repo, session, resource] = process.argv.slice(2);
const candidate = process.env.UCM_DAILY_WHEEL_BASE || process.env.UCM_ARTIFACT_KIND === 'mooncake';
let workflow = path.join(repo, candidate ? 'workflows/daily-wheel.json' : 'workflows/daily.json');
if (candidate && process.env.UCM_CASE_PROFILE) {
  const plan = JSON.parse(fs.readFileSync(process.env.UCM_CASE_PROFILE, 'utf8'));
  workflow = path.join(session, 'workflow.json');
  fs.writeFileSync(workflow, JSON.stringify(plan.workflow, null, 2));
}
const step = process.env.UCM_STEP_SECONDS ?? '3600';
if (!/^[1-9][0-9]{0,5}$/.test(step)) throw Error("Invalid step_seconds");
const task = path.join(repo, 'tasks/daily/dispatch.sh');
fs.writeFileSync(process.env.UCM_WORKFLOW_CONFIG, JSON.stringify({
  runId: fs.readFileSync(path.join(session, 'run-id'), 'utf8').trim(), adapter: 'process', taskShell: 'bash', taskScript: task, cleanupScript: task,
  // The shared flock on fd 9 protects the device group. Keep the CLI marker local to this run.
  taskCwd: repo, runsDir: session, workflow, resourceKey: resource, timeoutMs: Number(step) * 1000,
}, null, 2));
JS
if [[ $mode == dsh ]]; then
  : "${UCM_DSH_API_KEY:?}" "${UCM_DSH_UPSTREAM:?}" "${UCM_DSH_MODEL:?}"
  command -v "${UCM_DSH_BIN:-dsh}" >/dev/null
  phase=workflow
  if [[ -n ${UCM_DAILY_TIMEOUT:-} ]]; then
    timeout --foreground --kill-after=30s "$UCM_DAILY_TIMEOUT" node "$repo/examples/existing-vllm/run-dsh.mjs"
  else
    node "$repo/examples/existing-vllm/run-dsh.mjs"
  fi
else
  unset UCM_DSH_API_KEY
  phase=workflow
  timeout --foreground --kill-after=30s "${UCM_DAILY_TIMEOUT:-60m}" node "$repo/cli.mjs" run script success --config "$UCM_WORKFLOW_CONFIG"
fi
phase=passed
