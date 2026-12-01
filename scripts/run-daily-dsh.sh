#!/usr/bin/env bash
exec bash "$(dirname "$0")/run-daily.sh" dsh "$@"
