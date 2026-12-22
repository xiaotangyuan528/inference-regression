#!/usr/bin/env bash
# Supply only the Dockerfile and bootstrap, never reports, model weights or credentials.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${ENGINE_IMAGE:?Set ENGINE_IMAGE to a registry digest or the full ID of a local ARM64 engine image}"
: "${OUTPUT_IMAGE:?Set OUTPUT_IMAGE to a new local image tag}"
if docker image inspect "$OUTPUT_IMAGE" >/dev/null 2>&1; then
  echo 'OUTPUT_IMAGE already exists. Reuse its verified ID or choose an unused local tag.' >&2
  exit 2
fi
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
pins=$(python3 scripts/daily/toolchain.py)
read -r node_pin dsh_pin wrapt_pin <<<"$pins"
build=(--build-arg NODE_VERSION="$node_pin" --build-arg DSH_VERSION="$dsh_pin"
       --build-arg WRAPT_VERSION="$wrapt_pin" --build-arg ENGINE_IMAGE="$base" --label "kvclient.daily.base=$ENGINE_IMAGE" -t "$OUTPUT_IMAGE")
# Only the 950 vLLM profile requests the reviewed v0.30.0 kernel compatibility fix.
# Existing single-model installers use the site default. Other profiles can request a plain layer.
case "${1:-site}" in
  site|plain) ;;
  *) echo 'Usage: bash scripts/build-daily-image.sh [site|plain]' >&2; exit 2 ;;
esac
if [[ ${1:-site} == site && ${UCM_INSTALL_ENVIRONMENT:-} == a5 ]]; then
  build+=(--build-arg ASCEND_SWIGLU_FIX=1 --label kvclient.daily.swiglu_recipe=06aac4532fc338f4db85c4cc71a0d84074de5f15)
fi
if [[ -n ${UCM_DAILY_TOOLS_DIR:-} ]]; then
  inputs=$(realpath -e "$UCM_DAILY_TOOLS_DIR")
  pins=$(python3 scripts/daily/toolchain.py node_file node_sha dsh_file dsh_sha wrapt_file wrapt_sha)
  read -r node node_sha dsh dsh_sha wrapt wrapt_sha <<<"$pins"
  (
    cd "$inputs"
    for file in "$node" "$dsh" "$wrapt" dsh.sha256; do
      [[ -s $file && -f $file && ! -L $file ]] || { echo "Missing regular file: $file" >&2; exit 2; }
    done
    [[ $(cat dsh.sha256) == "$dsh_sha" ]] || { echo 'FAILED: unexpected DSH toolchain digest' >&2; exit 2; }
    printf '%s  %s\n' "$node_sha" "$node" "$wrapt_sha" "$wrapt" "$dsh_sha" "$dsh" | sha256sum -c -
  )
  tar -cf - docker/daily/ascend_swiglu.py docker/daily/Dockerfile.offline scripts/daily/{toolchain.py,toolchain.json,fixed-tools.sh} -C "$inputs" "$node" "$dsh" "$wrapt" |
    docker build -f docker/daily/Dockerfile.offline --network=none "${build[@]}" -
else
  tar -cf - docker/daily/ascend_swiglu.py docker/daily/Dockerfile scripts/restore-daily-tools.sh scripts/daily/{toolchain.py,toolchain.json} |
    docker build -f docker/daily/Dockerfile "${build[@]}" -
fi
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
echo '镜像自检开始，容器断网，DSH 使用本地模拟响应。以下运行 ID 和结果仅用于检查镜像工具。'
docker run --rm --network none --entrypoint /bin/bash -v "$PWD:/repo:ro" -w /repo "$image" -ec '
  source scripts/daily/fixed-tools.sh
  python tests/dsh_loopback.py
' 2>&1 | sed 's/^/[镜像自检] /'
echo '镜像自检通过。后续用例的实际编排模式见 DAILY_MODE，结果见该批次报告。'
printf 'DAILY_IMAGE=%s\n' "$image"
