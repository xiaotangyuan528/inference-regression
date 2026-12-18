#!/usr/bin/env bash
# Compatibility entry. Use the installed site for credentials, mirror, image and model pins.
set -euo pipefail
cd "$(dirname "$0")/../../.."
exec /usr/bin/python3 daily.py run --case TC-02 --shared "$@"
