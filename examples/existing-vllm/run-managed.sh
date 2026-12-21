#!/usr/bin/env bash
set -euo pipefail
exec bash "$(dirname "$0")/../../tasks/legacy/run-managed.sh" "$@"
