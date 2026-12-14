#!/usr/bin/env bash
set -euo pipefail
job=${RUN_OUTPUT:?}
check="${DAILY_RUNTIME:-$job/runtime}"
repo=$(cd "$(dirname "$0")/../.." && pwd)
handler="$repo/examples/existing-vllm/managed-task.sh"
if [[ $1 == cleanup ]]; then exec bash "$handler" cleanup; fi
(cd "$job" && sha256sum -c "${DAILY_CHECKSUM:-$job/wheel.sha256}")
if [[ ${UCM_ARTIFACT_KIND:-} == mooncake ]]; then
  python "$repo/tasks/daily/plugin.py" verify
  export MC_EXTERNAL_STORE_PLUGIN="$check/plugin/lib/libkvclient_mooncake_plugin.so"
  export LD_LIBRARY_PATH="$check/plugin/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  export UCM_SOURCE_DIR="$check" ENABLE_UCM_PATCH=0
  export UCM_VERIFIED_SOURCE_COMMIT="${DAILY_COMMIT:?}"
  exec bash "$handler" "$@"
fi
source "$check/runtime-env/bin/activate"
site=$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
export PYTHONPATH="$site${PYTHONPATH:+:$PYTHONPATH}"
export PATH="$check/bin:$PATH"
export UCM_SOURCE_CONFIG="$check/fake.yaml"
export UCM_SOURCE_DIR="$job/source"
if [[ -n ${UCM_DAILY_WHEEL_BASE:-} ]]; then
  export UCM_SOURCE_DIR="$check" UCM_VERIFIED_SOURCE_COMMIT="${DAILY_COMMIT:?}"
fi
exec bash "$handler" "$@"
