#!/usr/bin/env bash
set -euo pipefail
job=${RUN_OUTPUT:?}
check="${DAILY_RUNTIME:-$job/runtime}"
repo=$(cd "$(dirname "$0")/../.." && pwd)
handler="$repo/examples/existing-vllm/managed-task.sh"
if [[ $1 == cleanup ]]; then exec bash "$handler" cleanup; fi
(cd "$job" && sha256sum -c "${DAILY_CHECKSUM:-$job/wheel.sha256}")
source "$check/runtime-env/bin/activate"
site=$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
export PYTHONPATH="$site${PYTHONPATH:+:$PYTHONPATH}"
export PATH="$check/bin:$PATH"
export UCM_SOURCE_DIR="${DAILY_SOURCE:-$job/source}" UCM_SOURCE_CONFIG="$check/fake.yaml"
exec bash "$handler" "$@"
