#!/usr/bin/env bash
set -euo pipefail
umask 077

root="${UCM_DOCKER_WORK_ROOT:-/data/zsx}"
sources="$(dirname "$0")/../tasks/daily/artifact_sources.py"
url=${UCM_GIT_URL:-$(python3 "$sources")}
ref=${UCM_BUILD_REF:-$(python3 "$sources" --ref)}
image=$(docker image inspect "${UCM_DAILY_IMAGE:-quay.io/ascend/vllm-ascend:v0.23.0}" --format '{{.Id}}')
mkdir -p "$root/reports"
root=$(cd "$root" && pwd)
work=$(mktemp -d "$root/reports/docker-fake-wheel.XXXXXXXX")
printf 'WHEEL_RUN=%s\n' "$work"
finish() {
  local rc=$?
  printf '%s\n' "$rc" > "$work/exit-code"
  printf '\nBUILD_EXIT=%s\n证据目录：%s\n' "$rc" "$work"
}
trap finish EXIT
exec > >(tee "$work/build.log") 2>&1
df -h "$work"
export GIT_TERMINAL_PROMPT=0
if [[ $ref =~ ^[0-9a-f]{40}$ ]]; then
  sha=$ref
else
  resolved=$(timeout 60s git ls-remote --exit-code "$url" "$ref")
  read -r sha actual_ref <<< "$resolved"
  [[ $sha =~ ^[0-9a-f]{40}$ && $actual_ref == "$ref" ]]
fi
git init -q "$work/source"
timeout 180s git -C "$work/source" fetch --depth 1 "$url" "$sha"
git -C "$work/source" checkout --detach "$sha"
test "$(git -C "$work/source" rev-parse HEAD)" = "$sha"
printf '%s\n' "$sha" > "$work/ucm-commit.txt"
printf '%s\n' "$image" > "$work/base-image.txt"
printf '%s\n' PLATFORM=ascend ENABLE_SPARSE=false BUILD_UCM_ASU=1 \
  'FAKE=CMake default' AIV=OFF AICPU=OFF > "$work/build-options.txt"

docker run --rm -i --network host \
  -v "$work:/work" \
  -e http_proxy -e https_proxy -e HTTP_PROXY -e HTTPS_PROXY \
  -e no_proxy -e NO_PROXY -e PIP_INDEX_URL \
  --workdir /work --entrypoint /bin/bash "$image" -s <<'CONTAINER'
set -euo pipefail
test "$(uname -m)" = aarch64
export PLATFORM=ascend ENABLE_SPARSE=false BUILD_UCM_ASU=1
export BUILD_KV_CLIENT_PROVIDER_AIV=0 BUILD_KV_CLIENT_PROVIDER_AICPU=0

python -m venv --system-site-packages /work/build-env
builder=/work/build-env/bin/python
"$builder" -m pip install build wheel 'setuptools>=64'
cd /work/source
"$builder" -m build --no-isolation --wheel --outdir /work/dist

cd /work
shopt -s nullglob
wheels=(dist/*.whl)
test "${#wheels[@]}" -eq 1
"$builder" - "${wheels[0]}" <<'PY'
import sys
from pathlib import PurePosixPath
from zipfile import ZipFile

required = {"libasustore.so", "libkv_client.so", "libkv_transport.so"}
with ZipFile(sys.argv[1]) as wheel:
    missing = required - {PurePosixPath(name).name for name in wheel.namelist()}
if missing:
    raise SystemExit("Wheel 缺少动态库：" + ", ".join(sorted(missing)))
PY
sha256sum "${wheels[0]}" > wheel.sha256
sha256sum -c wheel.sha256
printf 'WHEEL_CONTENT_CHECK=passed\n'
CONTAINER
