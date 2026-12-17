#!/usr/bin/env bash
# Supply only the Dockerfile and bootstrap, never reports, model weights or credentials.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${ENGINE_IMAGE:?Set ENGINE_IMAGE to a registry digest or the full ID of a local ARM64 engine image}"
: "${OUTPUT_IMAGE:?Set OUTPUT_IMAGE to a new local image tag}"
base=$ENGINE_IMAGE
if [[ $ENGINE_IMAGE =~ ^sha256:[0-9a-f]{64}$ ]]; then
  [[ $(docker image inspect "$ENGINE_IMAGE" --format '{{.Id}} {{.Os}}/{{.Architecture}}') == "$ENGINE_IMAGE linux/arm64" ]] ||
    { echo 'Missing or mismatched local ARM64 base image' >&2; exit 2; }
  # FROM needs a named image with the classic Docker builder. Do not move any existing team tag.
  base="kvclient-local-base:${ENGINE_IMAGE#sha256:}"
  if ! docker image inspect "$base" >/dev/null 2>&1; then
    docker image tag "$ENGINE_IMAGE" "$base"
  fi
  [[ $(docker image inspect "$base" --format '{{.Id}}') == "$ENGINE_IMAGE" && $OUTPUT_IMAGE != "$base" ]] ||
    { echo 'Local base tag collision' >&2; exit 2; }
elif [[ ! $ENGINE_IMAGE =~ ^[a-z0-9][a-z0-9./:_-]+@sha256:[0-9a-f]{64}$ ]]; then
  echo 'Pin ENGINE_IMAGE by registry digest or full local image ID' >&2
  exit 2
fi
tar -cf - docker/daily/Dockerfile scripts/restore-daily-tools.sh |
  docker build -f docker/daily/Dockerfile --build-arg ENGINE_IMAGE="$base" --label "kvclient.daily.base=$ENGINE_IMAGE" -t "$OUTPUT_IMAGE" -
image=$(docker image inspect "$OUTPUT_IMAGE" --format '{{.Id}}')
[[ $image =~ ^sha256:[0-9a-f]{64}$ ]] || { echo 'Missing complete daily image ID' >&2; exit 2; }
if [[ $ENGINE_IMAGE == sha256:* ]]; then
  docker image inspect "$ENGINE_IMAGE" "$image" | python3 -c '
import json, sys
base, daily = json.load(sys.stdin)
layers = base["RootFS"]["Layers"]
if not layers or daily["RootFS"]["Layers"][:len(layers)] != layers:
    sys.exit("The daily image does not extend the requested engine image")
'
fi
docker run --rm --network none --entrypoint /bin/bash -v "$PWD:/repo:ro" -w /repo "$image" -ec '
  source scripts/daily/fixed-tools.sh
  python tests/dsh_loopback.py
'
printf 'DAILY_IMAGE=%s\n' "$image"
