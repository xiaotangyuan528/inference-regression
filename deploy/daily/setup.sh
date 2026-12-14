#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
[[ $(pwd -P) == /opt/inference-regression ]] || { echo 'Deploy checkout at /opt/inference-regression'; exit 2; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 2)'
dir=/etc/ucm-daily
install -d -m 700 "$dir"
seed() {
  if [[ ! -e "$dir/$2" ]]; then install -m 600 "$1" "$dir/$2"; fi
}
seed deploy/daily/daily.env.example daily.env
seed deploy/daily/mooncake.example.json mooncake.json
seed examples/nightly.json nightly.json
for unit in kvclient-daily.service kvclient-daily.timer kvclient-master.service; do
  install -m 644 "deploy/daily/$unit" "/etc/systemd/system/$unit"
done
systemctl daemon-reload
echo 'Units installed. Review /etc/ucm-daily before enabling the timer.'
