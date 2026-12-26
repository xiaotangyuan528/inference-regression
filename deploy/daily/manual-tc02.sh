#!/usr/bin/env bash
# One read-only candidate trial. No credentials, site installation or systemd changes.
set -euo pipefail
umask 077
# A one-shot trial gets only TC02_* settings and the caller's trusted CA.
for setting in "${!UCM_@}"; do
  if [[ $setting != UCM_CA_BUNDLE ]]; then unset "$setting"; fi
done
unset GITHUB_TOKEN GH_TOKEN GIT_SSL_NO_VERIFY HARNESS_ALLOW_INSECURE_TLS
repo=https://github.com/xiaotangyuan528/inference-regression
release_tag=tc02-a2-20261226.2
rev=
archive_sha=
trial_version=
wheel_pin=
# The repository copy is only a TLS-verified bootstrap. Packaged launchers carry immutable pins.
if [[ -z $rev ]]; then
  dir=$(mktemp -d)
  trap 'rm -f -- "$dir/entry.sh" "$dir/SHA256SUMS"; rmdir "$dir"' EXIT
  url="$repo/releases/download/$release_tag"
  get=(curl -q -fLsS --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 90 --retry 2)
  "${get[@]}" -o "$dir/entry.sh" "$url/manual-tc02.sh"
  "${get[@]}" -o "$dir/SHA256SUMS" "$url/SHA256SUMS"
  hash=$(awk '$2=="manual-tc02.sh"{print $1}' "$dir/SHA256SUMS")
  [[ "$hash" =~ ^[0-9a-f]{64}$ ]] && grep -Eq '^rev=[0-9a-f]{40}$' "$dir/entry.sh" && grep -Fxq "release_tag=$release_tag" "$dir/entry.sh" || exit 2
  printf '%s  %s\n' "$hash" "$dir/entry.sh" | sha256sum -c -
  bash "$dir/entry.sh" "$@"
  exit 0
fi
target=${1:-a5}
case "$target" in
  # Packaged environment defaults
  *) echo '请选择部署包中已配置的环境，例如 bash manual-tc02.sh a5 [local-base-image]' >&2; exit 2 ;;
esac
base=${2:-$base}
# TC02_WORK historically names the parent. UCM_DOCKER_WORK_ROOT names the workspace itself.
parent=${TC02_WORK:-$parent}
parent=${parent%/}
if [[ -n ${UCM_DOCKER_WORK_ROOT:-} && -z ${TC02_WORK:-} ]]; then
  root=${UCM_DOCKER_WORK_ROOT%/}
  parent=$(dirname -- "$root")
elif [[ ${parent##*/} == kvclient-daily ]]; then
  root=$parent
  parent=$(dirname -- "$root")
else
  root="$parent/kvclient-daily"
fi
test "$#" -le 2 && [[ $root == /* && $root != / && $parent != / && -d $parent && $base != -* ]] || exit 2
export UCM_MODEL="${TC02_MODEL:-$model}"
test -s "$UCM_MODEL/config.json" || { echo "未找到 $UCM_MODEL/config.json，请用 TC02_MODEL 指定 W8A8 目录" >&2; exit 2; }
for tool in docker git npu-smi curl python3 tar sha256sum; do command -v "$tool" >/dev/null || { echo "缺少 $tool"; exit 2; }; done
docker image inspect "$base" --format '{{.Id}} {{.Os}}/{{.Architecture}}' ||
  { echo "请传入本机已有的 $target 基础镜像或完整镜像 ID，未自动拉取镜像" >&2; exit 2; }
[[ $root != *:* && $(realpath -m -- "$root/packages") == "$root/packages" ]] || exit 2
mkdir -p -m 700 -- "$root/packages"
work=$(mktemp -d "$root/packages/tc02-$target.XXXXXXXX")
echo "TC02_WORK=$work"
echo "TC-02 | $target | script | TP8 | W8A8 | ${TC02_WHEEL_VERSION-$trial_version} | 不通知、不发布"
export UCM_INSTALL_CASE=TC-02 UCM_INSTALL_MODE=script UCM_INSTALL_ENVIRONMENT=$target ENGINE_IMAGE=$base
export UCM_INSTALL_WORK_ROOT=$root UCM_DOCKER_WORK_ROOT=$root UCM_DAILY_ARCHIVE=$root
export UCM_NOTIFY_WHEN=off UCM_RC_PUBLISH=0 UCM_AUTO_BUILD=0 GIT_TERMINAL_PROMPT=0 PYTHONDONTWRITEBYTECODE=1
exec > >(tee -a "$work/launch.log") 2>&1
shared=${TC02_SHARED:-1}
trial=()
case "$shared" in
  0) setup=(--exclusive); echo '本次使用空闲卡，要求独占' ;;
  1) trial=(--shared); setup=(--shared); echo '本次按共享模式检查八张卡的健康、进程和剩余 HBM，不操作已有进程' ;;
  *) echo 'TC02_SHARED 只支持 0 或 1' >&2; exit 2 ;;
esac
fraction=${TC02_GPU_MEMORY_UTILIZATION:-}
minimum=
if [[ -n $reserve && $shared == 1 && -z $fraction ]]; then fraction=auto; fi
if [[ $fraction == auto ]]; then
  [[ $shared == 1 && -n $reserve ]] || { echo '自动预算仅适用于配置了预留量的共享试跑' >&2; exit 2; }
elif [[ -n ${TC02_HBM_RESERVE_GIB:-} ]]; then
  echo 'TC02_HBM_RESERVE_GIB 仅适用于配置了预留量的共享自动预算，请勿与固定比例同时设置' >&2; exit 2
elif [[ -n $fraction ]]; then
  [[ $shared == 1 && $fraction =~ ^0[.][0-9]{1,6}$ && ! $fraction =~ ^0[.]0+$ ]] ||
    { echo 'TC02_GPU_MEMORY_UTILIZATION 仅允许在共享时设置，例如 0.50' >&2; exit 2; }
fi
download=()
case "${TC02_PINNED_TLS_EXCEPTION:-0}" in
  0) ;;
  1) echo '仅本轮允许公开下载跳过证书验证，核对工具包、清单和 Wheel 的独立摘要。'
     download=(-k)
     export UCM_DAILY_INSECURE_DOWNLOADS=1 UCM_DAILY_WHEEL_MANIFEST_SHA256="$wheel_pin" ;;
  *) echo 'TC02_PINNED_TLS_EXCEPTION 仅允许 0 或 1' >&2; exit 2 ;;
esac
archive=${TC02_TOOLS_ARCHIVE:-$work/tc02-a2.tar}
if [[ ! -f $archive ]]; then
  test -z "${TC02_TOOLS_ARCHIVE:-}" || { echo '指定归档不存在' >&2; exit 2; }
  echo '下载 ARM64 工具包，约 237 MB，下载后校验 SHA-256'
  curl -q "${download[@]}" -fLsS --proto '=https' --proto-redir '=https' --retry 2 --connect-timeout 15 --max-time 1800 -o "$archive" "$repo/releases/download/$release_tag/tc02-a2.tar"
fi
printf '%s  %s\n' "$archive_sha" "$archive" | sha256sum -c - || { echo "归档与 $release_tag 不匹配。请取消 TC02_TOOLS_ARCHIVE 或提供本版归档。" >&2; exit 2; }
tar -xf "$archive" -C "$work"
kit="$work/tc02-a2"
(cd "$kit" && sha256sum -c SHA256SUMS)
[[ "$(cat "$kit/framework-commit.txt")" == "$rev" ]] || { echo '归档内框架版本与手动入口不一致' >&2; exit 2; }
branch=$(cat "$kit/framework-branch.txt")
git check-ref-format "refs/heads/$branch"
git clone --quiet --no-local --single-branch --branch "$branch" "$kit/framework.bundle" "$work/app"
cd "$work/app"
test "$(git rev-parse HEAD)" = "$rev"
echo "TC02_FRAMEWORK=$rev"
if [[ -v TC02_WHEEL_VERSION ]]; then
  trial_version=$TC02_WHEEL_VERSION
  wheel_pin=$(python3 scripts/daily/wheel_catalog.py "$trial_version")
  if [[ ${TC02_PINNED_TLS_EXCEPTION:-0} == 1 ]]; then export UCM_DAILY_WHEEL_MANIFEST_SHA256="$wheel_pin"; fi
fi
mkdir .daily-deps
cp "$work/tc02-a2/pyyaml.zip" .daily-deps/
export UCM_DAILY_TOOLS_DIR="$work/tc02-a2/tools"
site="$work/nightly.json"
if [[ $fraction == auto ]]; then
  python3 scripts/daily/tc02_site.py defaults "$site" > "$work/defaults"
  mapfile -t defaults < "$work/defaults"
  export UCM_SHARED_HBM_RESERVE_GIB="${TC02_HBM_RESERVE_GIB:-${defaults[2]}}"
  [[ $UCM_SHARED_HBM_RESERVE_GIB =~ ^[1-9][0-9]{0,4}$ ]] || exit 2
  fraction=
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
python3 scripts/daily/nightly.py "$site" --plan --case TC-02 --version "$trial_version" --manifest-sha256 "$wheel_pin" "${trial[@]}" > "$work/plan.json"
python3 - "$work/plan.json" "$target" "$UCM_MODEL" "$shared" "$fraction" "$minimum" "$trial_version" <<'PY'
import json
import sys
_, path, environment, model, shared, fraction, minimum, version = sys.argv
with open(path, encoding="utf-8") as stream:
    plan = json.load(stream)
case = plan["cases"]["TC-02"]
if not (plan["environment"] == environment and plan["mode"] == "script"
        and plan["selection"] == {"source": "version", "version": version}
        and plan["enabledCases"] == ["TC-02"] and case["variant"] == "w8a8"
        and case["model"] == model and case["layerwise"] and case["exclusive"] == (shared == "0")
        and (not fraction or float(case["engineMemoryArgs"][-1]) == float(fraction))
        and (not minimum or case["minFreeHBMmb"] == int(minimum))):
    sys.exit("Unexpected case configuration")
print("本轮引擎选项", case.get("engineOptions", {}), "显存参数", case["engineMemoryArgs"], flush=True)
PY
echo "TC02_REPORT_ROOT=$UCM_DAILY_ARCHIVE"
exec python3 -u scripts/daily/nightly.py "$site" --case TC-02 --version "$trial_version" --manifest-sha256 "$wheel_pin" "${trial[@]}"
