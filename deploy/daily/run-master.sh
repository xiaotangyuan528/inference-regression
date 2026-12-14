#!/usr/bin/env bash
# Optional dedicated local Master. External Masters do not use this unit.
set -euo pipefail
config=${1:-/etc/ucm-daily/nightly.json}
image=$(python3 - "$config" <<'PY'
import json, re, sys
with open(sys.argv[1]) as f:
    cfg = json.load(f)
image = cfg["images"][cfg["cases"]["TC-03"]["image"]]
if not re.fullmatch("sha256:[a-f0-9]{64}", image):
    raise SystemExit("Expected a pinned Mooncake image")
print(image)
PY
)
exec docker run --rm --name ucm-daily-master --network host --entrypoint /bin/bash "$image" -ec '
  master=$(python -c "import sysconfig; print(sysconfig.get_path(\"platlib\") + \"/mooncake/mooncake_master\")")
  exec "$master" --rpc_address=127.0.0.1 --rpc_port=50051 --enable_metric_reporting=false
'
