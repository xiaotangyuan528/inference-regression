#!/usr/bin/env bash
set -euo pipefail
umask 077
repo=$(cd "$(dirname "$0")/.." && pwd)
: "${UCM_TEST_NPU:?Set the allocated physical NPU number or comma-separated list}"
[[ $UCM_TEST_NPU =~ ^(0|[1-9][0-9]*)(,(0|[1-9][0-9]*))*$ ]] || { echo "Invalid NPU list" >&2; exit 2; }
IFS=, read -ra physical_devices <<< "$UCM_TEST_NPU"
declare -A seen_devices
device_args=()
for device in "${physical_devices[@]}"; do
  [[ ! ${seen_devices[$device]+present} ]] || { echo "Duplicate NPU: $device" >&2; exit 2; }
  seen_devices[$device]=1
  device_args+=(--device "/dev/davinci$device")
done
logical_devices=$(seq -s, 0 "$((${#physical_devices[@]} - 1))")
resource_devices=${UCM_TEST_NPU//,/-}
root=${UCM_DOCKER_WORK_ROOT:-/home/kvclient-daily}
export UCM_DAILY_ARCHIVE=${UCM_DAILY_ARCHIVE:-$root/reports/ucm-daily}
export UCM_RESOURCE_KEY=${UCM_RESOURCE_KEY:-"$(hostname)-npu-$resource_devices"}
daily_python=python3
unset UCM_PARENT_SESSION
# shellcheck source=scripts/daily/session.sh
source "$repo/scripts/daily/session.sh"
if [[ ${UCM_DAILY_INSECURE_DOWNLOADS:-0} == 1 ]]; then
  [[ $mode == script && -n ${UCM_DAILY_WHEEL_BASE:-} && ${UCM_DAILY_WHEEL_MANIFEST_SHA256:-} =~ ^[a-f0-9]{64}$ ]] || {
    echo 'Temporary TLS exception requires script mode, a candidate Release and its pinned manifest SHA-256' >&2
    exit 2
  }
fi
if [[ -n ${UCM_SESSION_INDEX:-} ]]; then
  index_dir=$(dirname "$UCM_SESSION_INDEX")
  [[ $(basename "$UCM_SESSION_INDEX") == "$UCM_DAILY_CASE" && $UCM_DAILY_CASE =~ ^TC-[0-9]{2,6}$ ]]
  if [[ $(basename "$index_dir") == indices ]]; then
    batch_dir=$(dirname "$index_dir")
    [[ $(basename "$batch_dir") =~ ^(daily|manual|trial|check|build)-[0-9]{6}-[a-z0-9_]{8}$ &&
       $(basename "$(dirname "$batch_dir")") =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ &&
       $archive == "$batch_dir/$UCM_DAILY_CASE/work" &&
       $(realpath -e "$archive") == "$archive" && $(realpath -e "$index_dir") == "$index_dir" ]]
  else
    batch_dir=$index_dir
    [[ $(dirname "$batch_dir") == "$archive" && $(basename "$batch_dir") == batch.* ]]
  fi
  (set -C; printf '%s\n' "$session" > "$UCM_SESSION_INDEX")
  # The host coordinator passes the resolved site mode. Never switch a DSH batch on failure.
  [[ $mode == "${UCM_BATCH_MODE:-dsh}" ]] || { echo 'Daily batch mode mismatch' >&2; exit 2; }
  [[ ${UCM_DAILY_INSECURE_DOWNLOADS:-0} == 0 ]] || { echo 'Verified HTTPS required' >&2; exit 2; }
fi
phase=lock
# Use physical-card locks so a multi-card job cannot overlap a single-card job.
lock_dir=${UCM_DAILY_LOCK_DIR:-"$archive/locks"}
[[ -d $lock_dir && $(realpath -e "$lock_dir") == "$lock_dir" ]]
# Stable on the host across work disks and dates. Retain the old lock during migration.
host_locks=/run/lock/kvclient-daily
mkdir -p "$host_locks"
[[ ! -L $host_locks && -O $host_locks ]]
declare -A locked_dirs=()
for dir in "$host_locks" "$lock_dir" "$root/reports/ucm-daily/locks"; do
  [[ -d $dir && ! ${locked_dirs[$dir]+present} ]] || continue
  [[ $(realpath -e "$dir") == "$dir" ]]
  locked_dirs[$dir]=1
  for device in "${physical_devices[@]}"; do
    card_path=$dir/$(hostname)-npu-$device.host.lock
    [[ ! -L $card_path && ( ! -e $card_path || -f $card_path ) ]]
    exec {card_lock}>>"$card_path"
    flock -n "$card_lock" || { echo "Physical NPU already in use: $device" >&2; exit 2; }
  done
done
# Only the in-container group lock needs to be writable inside the workload.
# Host device and batch locks must stay outside every case's write boundary.
group_locks=$lock_dir/containers
mkdir -p "$group_locks"
[[ -O $group_locks && $(realpath -e "$group_locks") == "$group_locks" ]]
phase=docker-start
exec > >(tee "$session/docker.log") 2>&1
if [[ -n ${UCM_DAILY_CASE:-} ]]; then
  : "${UCM_DAILY_IMAGE:?Set the validated image for this case}"
  : "${UCM_MODEL:?Set the local model directory for this case}"
fi
fixed=0
if [[ $mode == dsh || -n ${UCM_SESSION_INDEX:-} ]]; then fixed=1; fi
if [[ $fixed == 1 && ! ${UCM_DAILY_IMAGE:-} =~ ^sha256:[a-f0-9]{64}$ ]]; then
  echo 'Daily workflow requires the complete ID of a prepared daily image' >&2
  exit 2
fi
image=$(timeout 30s docker image inspect "${UCM_DAILY_IMAGE:-quay.io/ascend/vllm-ascend:v0.23.0}" --format '{{.Id}}')
if [[ $fixed == 1 && $image != "$UCM_DAILY_IMAGE" ]]; then
  echo 'Docker image ID changed' >&2
  exit 2
fi
model=${UCM_MODEL:-/data/models/Qwen3-4B}
test -s "$model/config.json"
printf '%s\n' "$image" > "$session/image-id.txt"
printf 'NPU mapping: host=%s container logical=%s\n' "$UCM_TEST_NPU" "$logical_devices"
printf '%s\n' "$UCM_TEST_NPU" > "$session/physical-npus.txt"
args=(--rm --network host --shm-size "${UCM_SHM_SIZE:-2g}" --name "ucm-daily-$id"
  "${device_args[@]}" --device /dev/davinci_manager --device /dev/hisi_hdc
  -v "$repo:$repo:ro" -v "$session:$session" -v "$group_locks:$archive/locks" -v "$model:/models/daily:ro"
  -v /usr/local/Ascend/driver:/usr/local/Ascend/driver:ro -w "$repo"
  -e "UCM_TEST_NPU=$logical_devices" -e UCM_RESOURCE_KEY -e "UCM_PARENT_SESSION=$session" -e "UCM_DAILY_ARCHIVE=$archive"
  -e UCM_MODEL=/models/daily)
if [[ -n ${UCM_SESSION_INDEX:-} ]]; then
  staged=$(realpath -e "${UCM_STAGED_CANDIDATE:?Missing host download}")
  [[ -d $staged/dist && $staged == "$batch_dir"/inputs.*/* &&
     ${UCM_RELEASE_LOCK:-} =~ ^[0-9a-f]{64}$ ]] || { echo 'Invalid batch candidate' >&2; exit 2; }
  args+=(-v "$staged:/opt/ucm-daily-input:ro" -e UCM_STAGED_CANDIDATE=/opt/ucm-daily-input
    -e UCM_DAILY_FIXED_IMAGE=1)
fi
if [[ -n ${UCM_CASE_PLAN:-} ]]; then
  plan=$(realpath -e "$UCM_CASE_PLAN")
  [[ -s $plan && -n ${UCM_SESSION_INDEX:-} &&
     $plan == "$batch_dir/plans/$UCM_DAILY_CASE/case.json" ]] ||
      { echo 'Invalid case plan' >&2; exit 2; }
  args+=(-v "$(dirname "$plan"):/opt/daily-case:ro" -e UCM_CASE_PLAN=/opt/daily-case/case.json)
fi
if [[ $fixed == 0 ]]; then
  tools=${HARNESS_TOOLS_ROOT:-$root/.dsh-tools}
  mkdir -p "$tools"
  tools=$(cd "$tools" && pwd)
  args+=(-v "$tools:$tools" -e "HARNESS_TOOLS_ROOT=$tools")
fi
if [[ -n ${UCM_DAILY_NPU_POLICY:-} && -z ${UCM_CASE_PLAN:-} ]]; then
  args+=(-e UCM_DAILY_NPU_POLICY)
fi
if [[ -n ${UCM_MOONCAKE_CONFIG:-} ]]; then
  mc_config=$(realpath -e "$UCM_MOONCAKE_CONFIG")
  test -s "$mc_config"
  args+=(-v "$mc_config:/tmp/daily-mooncake.json:ro" -e UCM_MOONCAKE_CONFIG=/tmp/daily-mooncake.json)
fi
# Some A2 Docker installations ship without the optional docker-init binary.
case ${UCM_DOCKER_INIT:-0} in
  0) ;;
  1) args+=(--init) ;;
  *) echo 'UCM_DOCKER_INIT must be 0 or 1' >&2; exit 2 ;;
esac
# Use a host-managed trust bundle for downloads behind the corporate proxy.
if [[ -n ${UCM_CA_BUNDLE:-} ]]; then
  ca=$(realpath -e "$UCM_CA_BUNDLE")
  [[ -f $ca && -s $ca ]] || { echo "Invalid UCM_CA_BUNDLE" >&2; exit 2; }
  pem=/tmp/ucm-build-trust.pem
  args+=(-v "$ca:$pem:ro" -e "CURL_CA_BUNDLE=$pem" -e "GIT_SSL_CAINFO=$pem"
    -e "SSL_CERT_FILE=$pem" -e "PIP_CERT=$pem" -e "REQUESTS_CA_BUNDLE=$pem"
    -e "NODE_EXTRA_CA_CERTS=$pem")
fi
for dev in /dev/devmm_svm /dev/uburma /dev/ummu; do [[ ! -e $dev ]] || args+=(--device "$dev"); done
for item in /usr/local/dcmi /usr/local/bin/npu-smi /etc/hccn.conf; do [[ ! -e $item ]] || args+=(-v "$item:$item:ro"); done
for var in \
  http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY \
  UCM_TEST_PORT UCM_DAILY_CASE UCM_DAILY_MODEL_VARIANT UCM_DAILY_WHEEL_BASE UCM_DAILY_WHEEL_MANIFEST_SHA256 UCM_DAILY_INSECURE_DOWNLOADS UCM_DAILY_SOURCE_REF UCM_GIT_URL UCM_DAILY_TIMEOUT UCM_STEP_SECONDS UCM_ENGINE_READY_SECONDS PIP_INDEX_URL \
  UCM_RELEASE_LOCK UCM_DAILY_SDK_SHA UCM_DAILY_MC_SHA UCM_DAILY_MOONCAKE_BASE ASCEND_GLOBAL_RESOURCE_CONFIG; do
  args+=(-e "$var")
done
# Use the same trusted names as matrix.case_environment. Capture failures before reading any output.
launch_names=$("$daily_python" -BEsS "$repo/tasks/daily/npu_policy.py") || {
  echo "Cannot load NPU launch policy" >&2; exit 2
}
while IFS= read -r var; do
  [[ $var =~ ^[A-Z][A-Z0-9_]*$ ]] || { echo "Invalid NPU launch variable name" >&2; exit 2; }
  args+=(-e "$var")
done <<< "$launch_names"
if [[ $mode == dsh ]]; then
  args+=(-e "UCM_DSH_EVIDENCE_ROOT=$session/gateway" -e UCM_DSH_API_KEY -e UCM_DSH_UPSTREAM -e UCM_DSH_MODEL)
fi
rc=0
# Bound tool bootstrap and the Docker client as well as the inner workflow.
watchdog=()
if [[ -n ${UCM_SESSION_INDEX:-} && ${UCM_DAILY_TIMEOUT:-} =~ ^[1-9][0-9]{0,5}$ ]]; then
  cleanup_seconds=${UCM_CLEANUP_SECONDS:-600}
  [[ $cleanup_seconds =~ ^[1-9][0-9]{0,5}$ ]] || { echo "Invalid cleanup_seconds" >&2; exit 2; }
  watchdog=(timeout --kill-after=45s "$((UCM_DAILY_TIMEOUT + cleanup_seconds))s")
fi
cleanup_host_container() {
  local owner
  # The daemon may outlive the CLI. Only stop this session's labelled --rm container.
  owner=$(timeout --kill-after=5s 15s docker container inspect --format '{{index .Config.Labels "kvclient.daily.run"}} {{.Id}}' \
    "ucm-daily-$id" 2>/dev/null) || owner=
  if [[ $owner =~ ^$id\ ([a-f0-9]{64})$ ]]; then
    timeout --kill-after=5s 40s docker stop --time 20 "${BASH_REMATCH[1]}" || echo 'Check this session for residual resources' >&2
  fi
}
# With an initializing image ENTRYPOINT, /bin/bash must be its command, not its replacement.
case ${UCM_ASCEND_INIT:-0} in
  image) launch=("$image" /bin/bash) ;;
  0|1) launch=(--entrypoint /bin/bash "$image") ;;
  *) echo 'UCM_ASCEND_INIT must be 0, 1 or image' >&2; exit 2 ;;
esac
printf 'ASCEND_INIT=%s\n' "${UCM_ASCEND_INIT:-0}"
"${watchdog[@]}" docker run "${args[@]}" --label "kvclient.daily.run=$id" "${launch[@]}" -c '
  set -eu
  if [[ ${UCM_ASCEND_INIT:-0} == 1 ]]; then
    set +u
    for env in /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/cann-9.0.0/share/info/ascendnpu-ir/bin/set_env.sh; do
      if [[ -r "$env" ]]; then source "$env"; fi
    done
    if [[ -r /usr/local/Ascend/nnal/atb/set_env.sh ]]; then source /usr/local/Ascend/nnal/atb/set_env.sh --cxx_abi=1; fi
    set -u
  fi
  if [[ $1 == dsh || ${UCM_DAILY_FIXED_IMAGE:-0} == 1 ]]; then
    source scripts/daily/fixed-tools.sh "$1"
  elif [[ -n ${UCM_PREPARED_TOOLS:-} ]]; then
    source "$UCM_PREPARED_TOOLS/env.sh"
    test "$(node --version)" = "$(python scripts/daily/toolchain.py node)"
  elif [[ -r "$HARNESS_TOOLS_ROOT/env.sh" ]]; then
    source "$HARNESS_TOOLS_ROOT/env.sh"
  fi
  if [[ $1 == script && ${UCM_DAILY_FIXED_IMAGE:-0} == 0 ]] && ! command -v node >/dev/null; then
    bash scripts/restore-daily-tools.sh --node-only
    source "$HARNESS_TOOLS_ROOT/env.sh"
  fi
  exec bash scripts/run-daily.sh "$1"
' daily "$mode" &
docker_client=$!
wait "$docker_client" || rc=$?
# Preserve the inner phase when the workflow reached its own finalizer.
if [[ -s $session/worker-phase.txt ]]; then read -r phase < "$session/worker-phase.txt"; fi
exit "$rc"
