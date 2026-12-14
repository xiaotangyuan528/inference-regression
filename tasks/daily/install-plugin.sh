#!/usr/bin/env bash
set -euo pipefail
job=${RUN_OUTPUT:?}
here=$(cd "$(dirname "$0")" && pwd)
(cd "$job" && sha256sum -c "${DAILY_CHECKSUM:?}")
python "$here/plugin.py" install
export LD_LIBRARY_PATH="$job/runtime/plugin/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
python "$here/plugin.py" check | tee "$job/runtime/install-check.log"
