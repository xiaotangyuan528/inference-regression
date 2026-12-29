#!/usr/bin/env bash
set -euo pipefail
task_dir="$(cd "$(dirname "$0")" && pwd)"
if [[ ${UCM_ARTIFACT_KIND:-} == mooncake ]]; then
  export ENABLE_UCM_PATCH=0
else
  export ENABLE_UCM_PATCH=1
fi
port=${UCM_TEST_PORT:-18000}
export UCM_SERVICE_URL="http://127.0.0.1:$port"
export UCM_MODEL=${UCM_MODEL:-/models/Qwen2.5-0.5B-Instruct}
export REGRESSION_RUNS_DIR="$PWD/runs"
source_root=${UCM_SOURCE_DIR:-/workspace/code/unified-cache-management}
source_config=${UCM_SOURCE_CONFIG:-/workspace/kvcache_data/ucm_config.yaml}
session="$RUN_OUTPUT"
repo=$(cd "$task_dir/../.." && pwd)
probe=(node "$repo/tasks/legacy/probe.mjs")
if [[ -n ${UCM_CASE_PROFILE:-} && $1 != cleanup ]]; then
  probe=(python "$repo/tasks/daily/case_probe.py")
fi
export UCM_FAKE_CACHE_DIR="$session/cache"
mkdir -p "$UCM_FAKE_CACHE_DIR"
pidfile="$session/engine.pid"
stop_engine() {
  [[ -f $pidfile ]] || return 0
  local pid
  read -r pid < "$pidfile"
  [[ $pid =~ ^[1-9][0-9]*$ ]] || return 2
  if kill -0 -- "-$pid" 2>/dev/null; then
    local owned=false member field
    while read -r member; do
      # /proc environ is NUL-delimited. Some minimal Docker images lack GNU grep -z.
      while IFS= read -r -d '' field; do
        if [[ $field == "RUN_ID=$RUN_ID" ]]; then owned=true; break 2; fi
      done 2>/dev/null < "/proc/$member/environ" || continue
    done < <(ps -eo pid=,pgid= | awk -v group="$pid" '$2 == group {print $1}')
    "$owned" || { echo 'Cannot verify engine process group for this run' >&2; return 2; }
    kill -TERM -- "-$pid" 2>/dev/null || true
    for ((i=0;i<15;i++)); do
      kill -0 -- "-$pid" 2>/dev/null || break
      sleep 1
    done
    if kill -0 -- "-$pid" 2>/dev/null; then
      kill -KILL -- "-$pid" 2>/dev/null || true
      sleep 1
    fi
    if ps -eo pgid=,stat= | awk -v group="$pid" '$1 == group && $2 !~ /^Z/ {found=1} END {exit !found}'; then return 2; fi
  fi
  rm -f -- "$pidfile"
}
if [[ $1 == cleanup ]]; then stop_engine; exit; fi
prepare() {
: "${UCM_TEST_NPU:?Set UCM_TEST_NPU to an allocated, idle device}"
export ASCEND_RT_VISIBLE_DEVICES="$UCM_TEST_NPU"
transfer=$(python "$task_dir/fake_store.py" "$source_config" "$session/ucm.yaml" "$port" "${UCM_CASE_PROFILE:-}")
if [[ -n ${UCM_VERIFIED_SOURCE_COMMIT:-} ]]; then
  grep -Eq '^[a-f0-9]{40}$' "$UCM_VERIFIED_SOURCE_COMMIT"
else
  git -C "$source_root" rev-parse HEAD > "$session/ucm-commit.txt"
fi
}

start_engine() {
  local ready_seconds=${UCM_ENGINE_READY_SECONDS:-600}
  [[ $ready_seconds =~ ^[1-9][0-9]{0,5}$ ]] || { echo "Invalid UCM_ENGINE_READY_SECONDS" >&2; return 2; }
  if [[ -n ${UCM_CASE_PROFILE:-} ]]; then
    export UCM_LOG_PATH="$session/$1-ucm"
    export UCM_LOG_LEVEL=info
    export PYTHONHASHSEED=0
    mkdir -p "$UCM_LOG_PATH"
  fi
  local -a cmd=(vllm serve "$UCM_MODEL" --host 127.0.0.1 --port "$port" --kv-transfer-config "$transfer")
  if [[ -n ${UCM_CASE_PROFILE:-} ]]; then
    cmd=(python "$repo/tasks/daily/launch_case.py" "$UCM_CASE_PROFILE" "$session" "$port" "$transfer" "$1")
  fi
  (cd "$source_root"; exec setsid "${cmd[@]}") >"$session/$1.log" 2>&1 &
  engine=$!
  printf "%s\n" "$engine" > "$pidfile"
  python3 "$repo/tasks/daily/engine_health.py" "$session/$1.log" "$engine" "$port" "$ready_seconds"
}
step=${DAILY_ACTION_ID:-$1}
case "$1" in
  start) prepare; start_engine "${DAILY_ENGINE_LOG:-write-engine}" ;;
  stop) stop_engine ;;
  perf_seed|perf_measure)
    exec python "$task_dir/perf_probe.py" "$step" ;;
  request)
    mkdir -p "$session/$step"
    RUN_OUTPUT="$session/$step" "${probe[@]}" ;;
  write)
    unset UCM_WRITE_RUN_ID UCM_WRITE_ARTIFACTS
    mkdir -p "$session/$step"
    if [[ ${UCM_TEST_INJECT_WRITE_FAILURE:-0} == 1 ]]; then
      printf '%s\n' '{"checked":1,"passed":0,"failed":1,"checks":{"injected_write_failure":false}}' > "$session/$step/test-report.json"
      echo "Injected write failure" >&2
      exit 1
    fi
    UCM_MANAGED_COLD_START=1 RUN_OUTPUT="$session/$step" "${probe[@]}" ;;
  restart) stop_engine; prepare; start_engine "${DAILY_ENGINE_LOG:-readback-engine}" ;;
  readback)
    mkdir -p "$session/$step"
    UCM_WRITE_RUN_ID="$RUN_ID" UCM_WRITE_ARTIFACTS="$session/${DAILY_WRITE_STEP:-write}" \
      UCM_ASU_ERROR_COUNTERS=event-only RUN_OUTPUT="$session/$step" "${probe[@]}" ;;
  *) exit 64 ;;
esac
