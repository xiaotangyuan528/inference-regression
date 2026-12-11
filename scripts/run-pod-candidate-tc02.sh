#!/usr/bin/env bash
set -euo pipefail
umask 077

repo=$(cd "$(dirname "$0")/.." && pwd)
export UCM_DAILY_WHEEL_BASE=${1:?Usage: bash scripts/run-pod-candidate-tc02.sh RELEASE_ASSET_BASE [dsh|script]}
mode=${2:-dsh}
case "$mode" in dsh|script) ;; *) printf 'Expected dsh or script\n' >&2; exit 64 ;; esac

export UCM_DAILY_CASE=TC-02
export UCM_TEST_NPU=${UCM_TEST_NPU:-auto}
export UCM_MODEL=${UCM_MODEL:-/models/MiniMax-M2.7-w8a8-QuaRot}
export UCM_DAILY_ARCHIVE=${UCM_DAILY_ARCHIVE:-/workspace-genet/ucm-daily}
export UCM_DAILY_TIMEOUT=${UCM_DAILY_TIMEOUT:-120m}
export UCM_DSH_EVIDENCE_ROOT=${UCM_DSH_EVIDENCE_ROOT:-$UCM_DAILY_ARCHIVE/gateway}
export HCCL_OP_EXPANSION_MODE=${HCCL_OP_EXPANSION_MODE:-AIV}
export HCCL_BUFFSIZE=${HCCL_BUFFSIZE:-512}
export PYTORCH_NPU_ALLOC_CONF=${PYTORCH_NPU_ALLOC_CONF:-expandable_segments:True}
test -s "$UCM_MODEL/config.json"

export HARNESS_TOOLS_ROOT=${HARNESS_TOOLS_ROOT:-/workspace/.dsh-tools}
if [[ -r "$HARNESS_TOOLS_ROOT/env.sh" ]]; then source "$HARNESS_TOOLS_ROOT/env.sh"; fi
if ! command -v node >/dev/null || { [[ $mode == dsh ]] && ! command -v "${UCM_DSH_BIN:-dsh}" >/dev/null; }; then
  if [[ $mode == script ]]; then
    bash "$repo/scripts/restore-pod-tools.sh" --node-only
  else
    bash "$repo/scripts/restore-pod-tools.sh"
  fi
  source "$HARNESS_TOOLS_ROOT/env.sh"
fi
exec bash "$repo/scripts/run-daily.sh" "$mode"
