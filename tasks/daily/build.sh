#!/usr/bin/env bash
set -euo pipefail
job=${RUN_OUTPUT:?}
src="$job/source"
test "$(git -C "$src" rev-parse HEAD)" = "$(cat "$job/ucm-commit.txt")"
  export PLATFORM=ascend ENABLE_SPARSE=false
  export BUILD_UCM_ASU=1 BUILD_KV_CLIENT_PROVIDER_AIV=0 BUILD_KV_CLIENT_PROVIDER_AICPU=0
  printf '%s\n' 'PLATFORM=ascend' 'BUILD_UCM_ASU=1' 'FAKE=CMake default' 'AIV=OFF' 'AICPU=OFF' > "$job/build-options.txt"
  python -m venv --system-site-packages "$job/build-env"
  builder="$job/build-env/bin/python"
  "$builder" -m pip install build wheel 'setuptools>=64'
  (cd "$src" && "$builder" -m build --no-isolation --wheel --outdir "$job/dist") 2>&1 | tee "$job/build.log"

shopt -s nullglob
wheels=("$job"/dist/*.whl)
test "${#wheels[@]}" -eq 1
wheel=${wheels[0]}
python - "$wheel" <<'PY'
import sys
from pathlib import PurePosixPath
from zipfile import ZipFile

with ZipFile(sys.argv[1]) as archive:
    names = {PurePosixPath(name).name for name in archive.namelist()}
missing = {"libasustore.so", "libkv_client.so", "libkv_transport.so"} - names
if missing:
    raise SystemExit("Missing Wheel libraries: " + ", ".join(sorted(missing)))
PY


(cd "$job" && sha256sum "dist/${wheel##*/}") | tee "$job/wheel.sha256"
