#!/usr/bin/env bash
# Linux CPU checks. No production credentials or remote model service required.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
unset UCM_DSH_API_KEY UCM_DSH_UPSTREAM UCM_DSH_MODEL UCM_XIAOLUBAN_TOKEN UCM_XIAOLUBAN_RECEIVER
unset REGRESSION_ADAPTER REGRESSION_RUNS_DIR REGRESSION_TIMEOUT_MS
for flag in "$@"; do
  case "$flag" in
    --docker|--dsh) ;;
    *) echo "Usage: bash scripts/check-daily-offline.sh [--docker] [--dsh]" >&2; exit 64 ;;
  esac
done
paths=(scripts tasks deploy docker)
if [[ -d examples ]]; then paths+=(examples); fi
while IFS= read -r -d '' script; do
  bash -n "$script"
done < <(find "${paths[@]}" -name '*.sh' -type f -print0)
python3 scripts/daily/sync_deployment.py
python3 scripts/daily/nightly.py --plan >/dev/null
python3 -m unittest discover -s tests -p '*.py'
node --test tests/regression.test.mjs tests/daily.test.mjs
for flag in "$@"; do
  case "$flag" in
    --docker) node --test tests/docker.test.mjs ;;
    --dsh) python3 tests/dsh_loopback.py ;;
  esac
done
printf 'OFFLINE_CHECKS_OK\n'
