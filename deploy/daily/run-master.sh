#!/usr/bin/env bash
# Optional dedicated local Master. External Masters do not use this unit.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
config=${1:-$(python3 "$repo/scripts/daily/site_layout.py" site)/nightly.json}
image=$(python3 "$repo/scripts/daily/images.py" "$config" --master-image)
[[ $image =~ ^sha256:[a-f0-9]{64}$ ]] || exit 2
exec docker run --rm --name ucm-daily-master --network host --entrypoint /bin/bash "$image" -ec '
  master=$(python -c "import sysconfig; print(sysconfig.get_path(\"platlib\") + \"/mooncake/mooncake_master\")")
  exec "$master" --rpc_address=127.0.0.1 --rpc_port=50051 --enable_metric_reporting=false
'
