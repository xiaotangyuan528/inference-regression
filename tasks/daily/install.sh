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
python -m pip install --ignore-installed --no-deps "$wheel" 'wrapt==1.17.2'
# Prefer the installed Wheel while keeping the image's CANN Python paths.
site=$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
export PYTHONPATH="$site${PYTHONPATH:+:$PYTHONPATH}"
python - <<'PY' | tee "$check/install-check.log"
import sys
from pathlib import Path
import ucm
import vllm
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
