#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
/usr/bin/python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else "需要 /usr/bin/python3 3.9 或更新版本")'
dir=$(/usr/bin/python3 scripts/daily/site_layout.py site)
/usr/bin/python3 scripts/daily/site_layout.py bind
install -d -m 700 "$dir"
seed() {
  if [[ ! -e "$dir/$2" ]]; then install -m 600 "$1" "$dir/$2"; fi
}
if [[ -n ${UCM_INSTALL_SITE:-} ]]; then
  [[ ! -e $dir/nightly.json && ! -L $dir/nightly.json && -f $UCM_INSTALL_SITE && ! -L $UCM_INSTALL_SITE ]] || exit 2
  /usr/bin/python3 scripts/daily/tc02_site.py seed-site "$UCM_INSTALL_SITE" "$dir/nightly.json"
elif [[ -n ${UCM_DAILY_IMAGE:-} || -n ${UCM_MODEL:-} ]]; then
  : "${UCM_DAILY_IMAGE:?Supply the full ID of the prepared daily image}"
  : "${UCM_MODEL:?Supply the absolute path to the enabled model directory}"
  /usr/bin/python3 scripts/daily/tc02_site.py init "$dir/nightly.json" "$UCM_DAILY_IMAGE" "$UCM_MODEL"
else
  seed config/a2-site.json nightly.json
fi
seed deploy/daily/daily.env.example daily.env
seed deploy/daily/mooncake.example.json mooncake.json
rendered=$(mktemp -d)
trap 'rm -rf -- "$rendered"' EXIT
for unit in kvclient-daily.service kvclient-daily.timer kvclient-master.service; do
  /usr/bin/python3 scripts/daily/site_layout.py render "$unit" > "$rendered/$unit"
  install -m 644 "$rendered/$unit" "/etc/systemd/system/$unit"
done
systemctl daemon-reload
echo "Units installed. Review $dir before enabling the timer."
