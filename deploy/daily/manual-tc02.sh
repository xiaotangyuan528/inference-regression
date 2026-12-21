#!/usr/bin/env bash
# One read-only candidate trial. No credentials, site installation or systemd changes.
set -euo pipefail
umask 077
target=${1:-a5}
case "$target" in
  a5) base=${2:-quay.io/ascend/vllm-ascend:v0.30.0-a5}; parent=${TC02_WORK:-/home}; root=/home/models ;;
  a2) base=${2:-660ce23a8357}; parent=${TC02_WORK:-/data/zsx}; root=/data/models ;;
  *) echo 'Usage: bash manual-tc02.sh a5|a2 [local-base-image]' >&2; exit 2 ;;
esac
test "$#" -le 2 && [[ $parent == /* && -d $parent && $base != -* ]] || exit 2
export UCM_MODEL="${TC02_MODEL:-$root/MiniMax-M2.7-w8a8-QuaRot}"
test -s "$UCM_MODEL/config.json" || { echo "未找到 $UCM_MODEL/config.json，请用 TC02_MODEL 指定 W8A8 目录" >&2; exit 2; }
for tool in docker git npu-smi curl python3 tar sha256sum; do command -v "$tool" >/dev/null || { echo "缺少 $tool"; exit 2; }; done
docker image inspect "$base" --format '{{.Id}} {{.Os}}/{{.Architecture}}' ||
  { echo "请传入本机已有的 $target 基础镜像或完整镜像 ID，未自动拉取镜像" >&2; exit 2; }
work=$(mktemp -d "$parent/tc02-$target.XXXXXXXX")
echo "TC02_WORK=$work"
echo "TC-02 | $target | script | TP8 | W8A8 | rc10 | 不通知、不发布"
unset UCM_DSH_API_KEY UCM_DSH_MODEL UCM_DSH_UPSTREAM UCM_XIAOLUBAN_TOKEN UCM_XIAOLUBAN_RECEIVER GITHUB_TOKEN GH_TOKEN GIT_SSL_NO_VERIFY HARNESS_ALLOW_INSECURE_TLS UCM_DAILY_IMAGE UCM_KEEP_DAYS UCM_DAILY_DRILL UCM_INSTALL_SITE UCM_INSTALL_PUBLIC_PINS UCM_INSTALL_IMPORT_PROXY UCM_DAILY_INSECURE_DOWNLOADS
unset UCM_ARTIFACT_MIRROR UCM_DAILY_SOURCE_REF UCM_DAILY_WHEEL_BASE UCM_DAILY_FIXED_IMAGE
export UCM_INSTALL_MODE=script UCM_INSTALL_ENVIRONMENT=$target ENGINE_IMAGE=$base
export UCM_INSTALL_WORK_ROOT=$work UCM_DOCKER_WORK_ROOT=$work UCM_DAILY_ARCHIVE="$work/reports/ucm-daily"
export UCM_NOTIFY_WHEN=off UCM_RC_PUBLISH=0 UCM_AUTO_BUILD=0 GIT_TERMINAL_PROMPT=0 PYTHONDONTWRITEBYTECODE=1
exec > >(tee -a "$work/launch.log") 2>&1
repo=https://github.com/xiaotangyuan528/inference-regression
rev=1e00bdba71c67a5678a7c3962f87a1bdd9e2f973
shared=${TC02_SHARED:-1}
trial=()
case "$shared" in
  0) setup=(--exclusive); echo '本次使用空闲卡，要求独占' ;;
  1) trial=(--shared); setup=(--shared); echo '本次按共享模式检查八张卡的健康、进程和剩余 HBM，不操作已有进程' ;;
  *) echo 'TC02_SHARED 只支持 0 或 1' >&2; exit 2 ;;
esac
fraction=${TC02_GPU_MEMORY_UTILIZATION:-}
minimum=
if [[ $target == a5 && $shared == 1 && -z $fraction ]]; then fraction=auto; fi
if [[ $fraction == auto ]]; then
  [[ $shared == 1 && $target == a5 ]] || { echo '自动预算仅适用于 A5 共享试跑' >&2; exit 2; }
elif [[ -n ${TC02_HBM_RESERVE_GIB:-} ]]; then
  echo 'TC02_HBM_RESERVE_GIB 仅适用于 A5 共享自动预算，请勿与固定比例同时设置' >&2; exit 2
elif [[ -n $fraction ]]; then
  [[ $shared == 1 && $fraction =~ ^0[.][0-9]{1,6}$ && ! $fraction =~ ^0[.]0+$ ]] ||
    { echo 'TC02_GPU_MEMORY_UTILIZATION 仅允许在共享时设置，例如 0.50' >&2; exit 2; }
fi
transport=()
download=()
if [[ ${TC02_PINNED_TLS_EXCEPTION:-0} == 1 ]]; then
  echo '临时允许公开下载跳过证书验证，按固定提交和独立摘要校验。'
  transport=(-c http.sslVerify=false -c http.extraHeader=)
  download=(-k)
  export UCM_DAILY_INSECURE_DOWNLOADS=1 UCM_DAILY_WHEEL_MANIFEST_SHA256=4d088948176ae8b88f21da8f0e91f86a27eb4ba67657ea1f4565240dbf066f2c
fi
git init -q "$work/app"
cd "$work/app"
git -c credential.helper= "${transport[@]}" fetch --no-tags --depth=1 "$repo.git" "$rev"
test "$(git rev-parse FETCH_HEAD)" = "$rev"
git checkout -q --detach "$rev"
archive=${TC02_TOOLS_ARCHIVE:-$work/tc02-a2.tar}
if [[ ! -f $archive ]]; then
  test -z "${TC02_TOOLS_ARCHIVE:-}" || { echo '指定归档不存在' >&2; exit 2; }
  echo '下载 ARM64 工具包，约 237 MB，下载后校验 SHA-256'
  curl -q "${download[@]}" -fLsS --proto '=https' --proto-redir '=https' --retry 2 --connect-timeout 15 --max-time 1800 -o "$archive" "$repo/releases/download/tc02-a2-20261221.2/tc02-a2.tar"
fi
printf '%s  %s\n' 64df2bcd5a72174d9d936c6f721cca8a763dd0014eacee8ecd503c63ee575eae "$archive" | sha256sum -c -
tar -xf "$archive" -C "$work"
mkdir .daily-deps
cp "$work/tc02-a2/pyyaml.zip" .daily-deps/
export UCM_DAILY_TOOLS_DIR="$work/tc02-a2/tools"
site="$work/nightly.json"
if [[ $fraction == auto ]]; then
  python3 scripts/daily/trial_budget.py "$work/hbm.json" "${TC02_HBM_RESERVE_GIB:-8}" > "$work/budget-inputs"
  mapfile -t budget < "$work/budget-inputs"
  [[ ${#budget[@]} == 2 ]] || exit 2
  fraction=${budget[0]}
  minimum=${budget[1]}
  setup+=("$fraction" "$minimum")
elif [[ -n $fraction ]]; then
  echo "本轮每卡固定显存预算比例为 $fraction"
  setup+=("$fraction")
fi
echo "检查模型、基础镜像、设备和工作盘"
python3 scripts/daily/tc02_site.py inputs "$site" "${setup[@]}" > "$work/inputs"
mapfile -t chosen < "$work/inputs"
[[ ${#chosen[@]} == 2 && ${chosen[1]} =~ ^sha256:[a-f0-9]{64}$ ]] || exit 2
export ENGINE_IMAGE="${chosen[1]}" OUTPUT_IMAGE="kvclient-daily:trial-$(basename "$work" | tr '[:upper:]' '[:lower:]')"
bash scripts/build-daily-image.sh
image=$(docker image inspect "$OUTPUT_IMAGE" --format '{{.Id}}')
python3 scripts/daily/tc02_site.py init "$site" "$image" "${chosen[0]}" "${setup[@]}"
python3 scripts/daily/nightly.py "$site" --plan --case TC-02 "${trial[@]}" > "$work/plan.json"
python3 - "$work/plan.json" "$target" "$UCM_MODEL" "$shared" "$fraction" "$minimum" <<'PY'
import json
import sys
_, path, environment, model, shared, fraction, minimum = sys.argv
with open(path, encoding="utf-8") as stream:
    plan = json.load(stream)
case = plan["cases"]["TC-02"]
if not (plan["environment"] == environment and plan["mode"] == "script"
        and plan["enabledCases"] == ["TC-02"] and case["variant"] == "w8a8"
        and case["model"] == model and case["layerwise"] and case["exclusive"] == (shared == "0")
        and (not fraction or float(case["engineMemoryArgs"][-1]) == float(fraction))
        and (not minimum or case["minFreeHBMmb"] == int(minimum))):
    sys.exit("Unexpected case configuration")
print("本轮引擎选项", case.get("engineOptions", {}), "显存参数", case["engineMemoryArgs"], flush=True)
PY
echo "TC02_REPORT_ROOT=$UCM_DAILY_ARCHIVE"
exec python3 -u scripts/daily/nightly.py "$site" --case TC-02 --version 0.1.0rc10 "${trial[@]}"
