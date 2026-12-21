#!/usr/bin/env bash
set -euo pipefail
exec bash "$(dirname "$0")/../../tasks/daily/managed-task.sh" "$@"
