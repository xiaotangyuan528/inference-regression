#!/usr/bin/env bash
# Optional dedicated local Master. External Masters do not use this unit.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
config=$(python3 "$repo/scripts/daily/site_layout.py" site)/nightly.json
if (( $# )) && [[ $1 != --case ]]; then config=$1; shift; fi
if (( $# )) && [[ $# != 2 || $1 != --case ]]; then
  echo 'Usage: run-master.sh [nightly.json] [--case ID]' >&2
  exit 64
fi
info=$(python3 "$repo/scripts/daily/images.py" "$config" --local-master "$@")
read -r image port extra <<< "$info"
[[ $image =~ ^sha256:[a-f0-9]{64}$ && $port =~ ^[0-9]{1,5}$ && -z $extra ]] || exit 2
exec docker run --rm --name ucm-daily-master --network host --entrypoint /bin/bash "$image" -ec '
  master=$(python -c "import sysconfig; print(sysconfig.get_path(\"platlib\") + \"/mooncake/mooncake_master\")")
  exec "$master" --rpc_address=127.0.0.1 --rpc_port="$1" --enable_metric_reporting=false
' master "$port"
