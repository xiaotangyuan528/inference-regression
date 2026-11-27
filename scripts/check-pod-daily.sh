#!/usr/bin/env bash
set -euo pipefail
umask 077

repo=$(cd "$(dirname "$0")/.." && pwd)
cd "$repo"
if [ -z "${UCM_TEST_NPU:-}" ]; then
  read -rp '输入已分配的空闲 NPU 编号：' UCM_TEST_NPU </dev/tty
fi
: "${UCM_TEST_NPU:?Set UCM_TEST_NPU to an allocated idle device}"
export UCM_TEST_NPU
export UCM_DAILY_ARCHIVE=${UCM_DAILY_ARCHIVE:-/workspace-genet/ucm-daily}
export UCM_RESOURCE_KEY=${UCM_RESOURCE_KEY:-"$(hostname)-npu-$UCM_TEST_NPU"}
[[ "$UCM_RESOURCE_KEY" =~ ^[a-zA-Z0-9_.-]+$ ]] || { echo 'Invalid UCM_RESOURCE_KEY' >&2; exit 2; }
for tool in flock nohup git timeout; do command -v "$tool" >/dev/null; done
mkdir -p "$UCM_DAILY_ARCHIVE/locks"
UCM_DAILY_ARCHIVE=$(cd "$UCM_DAILY_ARCHIVE" && pwd)
check=$(mktemp -d "$UCM_DAILY_ARCHIVE/pod-check.XXXXXXXX")
printf 'POD_CHECK=%s\n' "$check"

runner="$repo/scripts/run-daily-fake-wheel.sh"
expect_failure() {
  local phase=$1 log=$2 run rc=0
  bash "$runner" > "$log" 2>&1 || rc=$?
  run=$(sed -n 's/^DAILY_RUN=//p' "$log")
  if [ "$rc" -ne 2 ] || [ -z "$run" ] ||
     [ "$(cat "$run/final-phase.txt")" != "$phase" ] || [ -e "$run/workflow.log" ]; then
    printf 'Expected failure in phase %s. See %s\n' "$phase" "$log" >&2
    return 1
  fi
}

(
  flock -n 9 || { echo "Resource already in use: $UCM_RESOURCE_KEY" >&2; exit 2; }
  expect_failure lock "$check/overlap.log" 9>&-
  echo 'OVERLAP_CHECK=passed'
) 9>"$UCM_DAILY_ARCHIVE/locks/$UCM_RESOURCE_KEY.lock"

UCM_DAILY_SOURCE_REF="refs/heads/invalid-${check##*/}" \
  expect_failure source "$check/source-failure.log"
echo 'MISSING_REF_CHECK=passed'

nohup bash -c '
  sleep 30
  rc=0
  bash "$1" || rc=$?
  printf "%s\n" "$rc" > "$2/exit-code"
  exit "$rc"
' bash "$runner" "$check" > "$check/delayed.log" 2>&1 < /dev/null &
printf '%s\n' "$!" > "$check/pid"
printf 'DELAYED_PID=%s\n查看进度：tail -f "%s/delayed.log"\n' "$!" "$check"
