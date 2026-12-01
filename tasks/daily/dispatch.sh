#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
case "$1" in
  source|build|install) exec bash "$here/$1.sh" ;;
  start|write|restart|readback) exec bash "$here/engine.sh" "$@" ;;
  cleanup) exec bash "$here/../../examples/existing-vllm/managed-task.sh" cleanup ;;
  *) exit 64 ;;
esac
