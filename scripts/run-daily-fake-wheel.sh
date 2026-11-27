#!/usr/bin/env bash
set -euo pipefail
umask 077

repo=$(cd "$(dirname "$0")/.." && pwd)
: "${UCM_TEST_NPU:?Set UCM_TEST_NPU to an allocated idle NPU}"
export UCM_TEST_NPU
# Use the allocation's resource ID if multiple workers share the archive.
resource=${UCM_RESOURCE_KEY:-"$(hostname)-npu-$UCM_TEST_NPU"}
[[ "$resource" =~ ^[a-zA-Z0-9_.-]+$ ]] || { echo 'Invalid UCM_RESOURCE_KEY' >&2; exit 2; }
archive=${UCM_DAILY_ARCHIVE:-/workspace-genet/ucm-daily}
mkdir -p "$archive/locks"
archive=$(cd "$archive" && pwd)
job=$(mktemp -d "$archive/daily.XXXXXXXX")
printf 'DAILY_RUN=%s\n' "$job"

phase=lock
finish() {
  local rc=$?
  trap - EXIT
  printf '%s\n' "$phase" > "$job/final-phase.txt"
  printf '%s\n' "$rc" > "$job/exit-code"
}
trap finish EXIT
exec 9>"$archive/locks/$resource.lock"
flock -n 9 || { echo "Resource already in use: $resource"; exit 2; }

exec > >(tee "$job/launch.log") 2>&1
phase=source
url=${UCM_GIT_URL:-https://github.com/ModelEngine-Group/unified-cache-management.git}
source_ref=${UCM_DAILY_SOURCE_REF:-refs/heads/develop}
resolved=$(GIT_TERMINAL_PROMPT=0 timeout 60 git ls-remote --exit-code "$url" "$source_ref")
read -r commit actual_ref <<< "$resolved"
[[ "$commit" =~ ^[a-f0-9]{40}$ && "$actual_ref" = "$source_ref" ]] || {
  echo "Could not uniquely resolve $source_ref" >&2
  exit 2
}
printf '%s\n' "$commit" > "$job/ucm-commit.txt"
git -C "$repo" rev-parse HEAD > "$job/framework-commit.txt"
export UCM_BUILD_REF="$commit" UCM_GIT_URL="$url" GIT_TERMINAL_PROMPT=0
unset UCM_REUSE_BUILD_DIR

phase=build-install-test
rc=0
timeout --foreground --kill-after=30s "${UCM_DAILY_TIMEOUT:-60m}" \
  bash "$repo/scripts/run-fake-wheel.sh" 2>&1 | tee "$job/workflow.log" || rc=$?
phase=archive
build=$(sed -n 's/^WHEEL_RUN=//p' "$job/workflow.log")
verify=$(sed -n 's/^WHEEL_VERIFY_RUN=//p' "$job/workflow.log")
engine=$(sed -n 's/^ENGINE_EVIDENCE=//p' "$job/workflow.log")
sed -n 's/^RUN_ID=//p' "$job/workflow.log" > "$job/test-run-ids.txt"
if [ -n "$build" ]; then
  for file in build.log build-options.txt; do
    if [ -f "$build/$file" ]; then cp "$build/$file" "$job/"; fi
  done
  if [ -s "$build/wheel.sha256" ]; then
    mkdir "$job/dist"
    cp "$build"/dist/*.whl "$job/dist/"
    read -r digest _ < "$build/wheel.sha256"
    wheel=("$job"/dist/*.whl)
    printf '%s  dist/%s\n' "$digest" "${wheel[0]##*/}" > "$job/wheel.sha256"
    (cd "$job" && sha256sum -c wheel.sha256)
  fi
fi
if [ -n "$verify" ] && [ -f "$verify/install-check.log" ]; then
  cp "$verify/install-check.log" "$job/"
fi
if [ -n "$engine" ]; then
  for file in write-engine.log readback-engine.log; do
    if [ -f "$engine/$file" ]; then cp "$engine/$file" "$job/"; fi
  done
fi
while IFS= read -r id; do
  [[ "$id" =~ ^[0-9a-f-]{36}$ ]] || exit 2
  cp -a "$repo/runs/$id" "$job/"
done < "$job/test-run-ids.txt"

if [ "$rc" -ne 0 ]; then
  phase=build-install-test
  if [ -n "$engine" ]; then phase=engine-or-functional-test
  elif [ -n "$verify" ]; then phase=wheel-install
  elif [ -n "$build" ] && [ -s "$build/wheel.sha256" ]; then phase=wheel-check
  else phase=wheel-build
  fi
  exit "$rc"
fi
test -s "$job/wheel.sha256"
test "$(wc -l < "$job/test-run-ids.txt")" -eq 2
grep -q '^WHEEL_VALIDATION_PASSED=' "$job/workflow.log"
phase=passed
printf 'DAILY_PASSED=%s\n' "$job"
