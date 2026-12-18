#!/usr/bin/env bash
# One A2 functional trial, from a separate checkout. Never write to the installed site.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../../.."
[[ $(uname -m) == aarch64 && $EUID == 0 ]] || { echo '请在 A2 宿主机执行'; exit 2; }
export PYTHONPATH=/opt/inference-regression/.daily-deps/pyyaml.zip
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
export UCM_NOTIFY_WHEN=off UCM_AUTO_BUILD=0 UCM_RC_PUBLISH=0
unset UCM_KEEP_DAYS UCM_DAILY_DRILL UCM_DSH_API_KEY UCM_XIAOLUBAN_TOKEN UCM_XIAOLUBAN_RECEIVER
# Keep the site proxy, but never inherit unrelated TLS exceptions from the interactive shell.
unset GIT_SSL_NO_VERIFY HARNESS_ALLOW_INSECURE_TLS
export UCM_DOCKER_WORK_ROOT=/data/zsx UCM_DAILY_ARCHIVE=/data/zsx/reports/ucm-daily
export UCM_ASCEND_INIT=1 HCCL_OP_EXPANSION_MODE=AIV HCCL_BUFFSIZE=512
export PYTORCH_NPU_ALLOC_CONF=expandable_segments:True
export UCM_DAILY_INSECURE_DOWNLOADS=${UCM_DAILY_INSECURE_DOWNLOADS:-0}
export UCM_DAILY_WHEEL_MANIFEST_SHA256=6c5674b39b8bd1ebea2aeb2c738280d95f49552a6a72cdccca9b7f3d6920dc63
trial=$(mktemp -d)
trap 'rm -f -- "$trial/nightly.json"; rmdir -- "$trial"' EXIT
/usr/bin/python3 - "$trial/nightly.json" <<'PY'
import json, sys
from pathlib import Path
sys.path.insert(0, 'tasks/daily')
import plans
site = plans.read(Path('/etc/ucm-daily/nightly.json'))
if site.get('version') != 2 or site.get('environment', 'a2') != 'a2':
    sys.exit('需要现有 A2 版本 2 站点')
resources = site.get('resources', {})
trial = plans.read(Path('testcases/kvclient/TC-02/shared-a2.yaml'))
budget = trial['gpu_memory_utilization']
minimum = max(trial['min_free_hbm_mb'], resources.get('min_free_hbm_mb', 0))
site.update(mode='script', test_root='testcases', suites=['kvclient'],
            resources=dict(resources, exclusive=False, gpu_memory_utilization=budget,
                           min_free_hbm_mb=minimum))
cfg = plans.site_config(site)
if cfg['enabled_cases'] != ['TC-02'] or 'TC-02' in cfg['errors']:
    sys.exit('本次只允许运行 TC-02，请核对试跑版本')
Path(sys.argv[1]).write_text(json.dumps(site), encoding='utf-8')
print(f'TC-02 | script | rc7 | TP8 | 共享 NPU | vLLM {budget:.2f} | 每卡至少 {minimum} MB 空闲 | 不通知、不发布')
PY
/usr/bin/python3 -u scripts/daily/nightly.py "$trial/nightly.json" --shared --replay-wheel 0.1.0rc7
