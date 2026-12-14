#!/usr/bin/env bash
# Supply only the Dockerfile and bootstrap, never reports, model weights or credentials.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${ENGINE_IMAGE:?Set ENGINE_IMAGE to the prepared engine repository with its sha256 digest}"
: "${OUTPUT_IMAGE:?Set OUTPUT_IMAGE to a new local image tag}"
[[ $ENGINE_IMAGE =~ ^[a-z0-9][a-z0-9./:_-]+@sha256:[0-9a-f]{64}$ ]] || { echo 'Pin ENGINE_IMAGE by registry digest' >&2; exit 2; }
tar -cf - docker/daily/Dockerfile scripts/restore-daily-tools.sh |
  docker build -f docker/daily/Dockerfile --build-arg ENGINE_IMAGE="$ENGINE_IMAGE" -t "$OUTPUT_IMAGE" -
image=$(docker image inspect "$OUTPUT_IMAGE" --format '{{.Id}}')
docker run --rm --network none --entrypoint /bin/bash -v "$PWD:/repo:ro" -w /repo "$image" -ec '
  source "$UCM_PREPARED_TOOLS/env.sh"
  python tests/dsh_loopback.py
'
printf 'DAILY_IMAGE=%s\n' "$image"
