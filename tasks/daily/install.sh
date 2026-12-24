#!/usr/bin/env bash
set -euo pipefail
here=$(dirname "$(realpath "$0")")
pins=$(python "$here/../../scripts/daily/toolchain.py" wrapt wrapt_file wrapt_sha wrapt_base)
read -r wrapt_version wrapt wrapt_sha wrapt_base <<<"$pins"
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
if [[ -n ${UCM_PREPARED_TOOLS:-} ]]; then
  python -m pip install --no-index --find-links "$UCM_PREPARED_TOOLS/wheels" \
    --ignore-installed --no-deps "$wheel" "wrapt==$wrapt_version"
elif [[ ${UCM_DAILY_INSECURE_DOWNLOADS:-0} == 1 ]]; then
  url=$wrapt_base/$wrapt
  curl -q -kfLsS --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 120 -o "$wrapt" "$url"
  printf '%s  %s\n' "$wrapt_sha" "$wrapt" | sha256sum -c -
  python -m pip install --no-index --ignore-installed --no-deps "$wheel" "./$wrapt"
else
  python -m pip install --ignore-installed --no-deps "$wheel" "wrapt==$wrapt_version"
fi
# Prefer the installed Wheel while keeping the image's CANN Python paths.
site=$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
export PYTHONPATH="$site${PYTHONPATH:+:$PYTHONPATH}"
python - "$here" <<'PY' | tee "$check/install-check.log"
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
output = Path(os.environ["RUN_OUTPUT"])
manifest = output / "wheel-result.json"
if manifest.is_file():
    data = json.loads(manifest.read_bytes())
    if data.get("build_type") == "nightly":
        sys.path.insert(0, sys.argv[1])
        import nightly_contract
        nightly_contract.install_evidence(output, data, location)
PY

mkdir "$check/bin"
cat > "$check/bin/vllm" <<'CLI'
#!/usr/bin/env bash
exec python -P -c 'from vllm.entrypoints.cli.main import main; main()' "$@"
CLI
chmod +x "$check/bin/vllm"
cp "$here/fake.yaml" "$check/fake.yaml"
