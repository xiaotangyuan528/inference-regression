#!/usr/bin/env bash
set -euo pipefail
job=${RUN_OUTPUT:?}
check="$job/runtime"
(cd "$job" && sha256sum -c wheel.sha256)
shopt -s nullglob
wheels=("$job"/dist/*.whl)
test "${#wheels[@]}" -eq 1
wheel=${wheels[0]}
mkdir "$check"
cd "$check"
python -m venv --system-site-packages "$check/runtime-env"
source "$check/runtime-env/bin/activate"
if [[ ${UCM_DAILY_INSECURE_DOWNLOADS:-0} == 1 ]]; then
  wrapt='wrapt-1.17.2-cp312-cp312-manylinux_2_17_aarch64.manylinux2014_aarch64.whl'
  url=https://files.pythonhosted.org/packages/73/54/3bfe5a1febbbccb7a2f77de47b989c0b85ed3a6a41614b104204a788c20e/$wrapt
  curl -q -kfLsS --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 120 -o "$wrapt" "$url"
  printf '%s  %s\n' 5bb1d0dbf99411f3d871deb6faa9aabb9d4e744d67dcaaa05399af89d847a91d "$wrapt" | sha256sum -c -
  python -m pip install --no-index --ignore-installed --no-deps "$wheel" "./$wrapt"
elif [[ -n ${UCM_PREPARED_TOOLS:-} ]]; then
  python -m pip install --no-index --find-links "$UCM_PREPARED_TOOLS/wheels" \
    --ignore-installed --no-deps "$wheel" 'wrapt==1.17.2'
else
  python -m pip install --ignore-installed --no-deps "$wheel" 'wrapt==1.17.2'
fi
# Prefer the installed Wheel while keeping the image's CANN Python paths.
site=$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
export PYTHONPATH="$site${PYTHONPATH:+:$PYTHONPATH}"
python - <<'PY' | tee "$check/install-check.log"
import sys
from pathlib import Path
import ucm
import importlib
import json
import os
profile = os.environ.get("UCM_CASE_PROFILE")
case = json.loads(Path(profile).read_text()) if profile else {}
importlib.import_module("sglang" if case.get("engine") == "sglang" else "vllm")
import yaml
from acl.rt import memcpy

print("ACL_IMPORT_OK")

location = Path(ucm.__file__).resolve()
if not location.is_relative_to(Path(sys.prefix).resolve()):
    raise SystemExit("UCM came from outside the Wheel environment: " + str(location))
print("UCM_FROM_WHEEL=" + str(location))
PY

mkdir "$check/bin"
cat > "$check/bin/vllm" <<'CLI'
#!/usr/bin/env bash
exec python -P -c 'from vllm.entrypoints.cli.main import main; main()' "$@"
CLI
chmod +x "$check/bin/vllm"
cp "$(dirname "$(realpath "$0")")/fake.yaml" "$check/fake.yaml"
