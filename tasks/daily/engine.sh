#!/usr/bin/env bash
set -euo pipefail
job=${RUN_OUTPUT:?}
check="$job/runtime"
repo=$(cd "$(dirname "$0")/../.." && pwd)
(cd "$job" && sha256sum -c wheel.sha256)
source "$check/runtime-env/bin/activate"
site=$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
export PYTHONPATH="$site${PYTHONPATH:+:$PYTHONPATH}"
export PATH="$check/bin:$PATH"
export UCM_SOURCE_DIR="$job/source" UCM_SOURCE_CONFIG="$check/fake.yaml"
exec bash "$repo/examples/existing-vllm/managed-task.sh" "$@"
