#!/usr/bin/env bash
# Run from the trusted transfer kit after verifying its SHA-256. Never edit a previous checkout.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
kit=$(pwd -P)
root=${UCM_INSTALL_ROOT:-/opt/inference-regression}
dir=${UCM_SITE_DIR:-/etc/ucm-daily}
site=$dir/nightly.json
for path in "$root" "$dir"; do
  [[ $path =~ ^/[a-zA-Z0-9._-]+(/[a-zA-Z0-9._-]+)+$ && $(realpath -m "$path") == "$path" ]] || exit 2
done
[[ $root/ != "$dir/"* && $dir/ != "$root/"* ]] || exit 2
action=${1:-prepare}
[[ $action == prepare || $action == check ]] || exit 64
[[ $(uname -s) == Linux && $(uname -m) == aarch64 && $EUID == 0 ]] ||
  { echo '请在 Linux ARM64 昇腾宿主机上以 root 运行。' >&2; exit 2; }
sha256sum -c SHA256SUMS
for command in git docker systemd-run systemctl npu-smi journalctl; do
  command -v "$command" >/dev/null || { echo "找不到 $command" >&2; exit 2; }
done
/usr/bin/python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else "需要 /usr/bin/python3 3.9 或更新版本")'
test -d /run/systemd/system || { echo '需要宿主机 systemd' >&2; exit 2; }
expected=$(cat framework-commit.txt)
branch=$(cat framework-branch.txt)
[[ $branch =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] && git check-ref-format "refs/heads/$branch" || exit 2
[[ $expected =~ ^[0-9a-f]{40}$ && ! -L $root && ! -L $site ]] || exit 2
checkout() {
  git clone --quiet --no-local --single-branch --branch "$branch" "$kit/framework.bundle" "$1"
  [[ $(git -C "$1" rev-parse HEAD) == "$expected" ]]
}
parser() {
  [[ ! -L "$1/.daily-deps" ]]
  install -d -m 700 "$1/.daily-deps"
  install -m 600 "$kit/pyyaml.zip" "$1/.daily-deps/pyyaml.zip"
}
if [[ -e $root ]] && [[ $(git -C "$root" rev-parse HEAD) != "$expected" || -n $(git -C "$root" status --porcelain) ]]; then
  echo "保留 $root 的现有工作。请在核对并备份后部署 $expected。" >&2
  exit 2
fi
if [[ ! -e $site ]]; then
  tmp=$(mktemp -d)
  trap 'rm -rf -- "$tmp"' EXIT
  checkout "$tmp/checkout"
  parser "$tmp/checkout"
  if [[ -n ${UCM_INSTALL_SITE:-} ]]; then
    /usr/bin/python3 "$tmp/checkout/scripts/daily/tc02_site.py" site-inputs "$UCM_INSTALL_SITE"
  else
    /usr/bin/python3 "$tmp/checkout/scripts/daily/tc02_site.py" defaults "$site" > "$tmp/defaults"
    mapfile -t defaults < "$tmp/defaults"
    [[ ${#defaults[@]} == 3 ]] || exit 2
    if [[ -z ${UCM_DAILY_IMAGE:-} && -z ${ENGINE_IMAGE:-} && -n ${defaults[0]} ]]; then
      export ENGINE_IMAGE="${defaults[0]}"
    fi
    if [[ -z ${UCM_INSTALL_WORK_ROOT:-} && -n ${defaults[1]} ]]; then export UCM_INSTALL_WORK_ROOT="${defaults[1]}"; fi
    if [[ -n ${defaults[2]} ]]; then export UCM_SHARED_HBM_RESERVE_GIB="${defaults[2]}"; fi
    if [[ -z ${UCM_DAILY_IMAGE:-} && -z ${ENGINE_IMAGE:-} && -t 0 && $action == prepare ]]; then
      read -r -p '支持昇腾 W8A8 的本地 vLLM-Ascend 基础镜像 ID 或名称  ' ENGINE_IMAGE
      export ENGINE_IMAGE
    fi
    inputs=$(/usr/bin/python3 "$tmp/checkout/scripts/daily/tc02_site.py" inputs "$site")
    mapfile -t values <<< "$inputs"
    [[ ${#values[@]} == 2 && ${values[0]} == /* && ${values[1]} =~ ^sha256:[0-9a-f]{64}$ ]] || exit 2
    export UCM_MODEL="${values[0]}"
    if [[ -z ${UCM_DAILY_IMAGE:-} ]]; then export ENGINE_IMAGE="${values[1]}"; fi
    export UCM_DAILY_TOOLS_DIR="$kit/tools"
    printf '本地镜像 %s\n' "${values[1]}"
  fi
  if [[ $action == check ]]; then
    echo 'HOST_INPUTS=ready 仅完成安装前检查。尚未配置通知和固定镜像，未安装服务。'
    exit 0
  fi
  rm -rf -- "$tmp"
  trap - EXIT
elif [[ $action == check ]]; then
  [[ -f $root/deploy/daily/tc02.sh ]] || { echo "缺少 $root，请先核对已有 $site 和安装目录" >&2; exit 2; }
  exec bash "$root/deploy/daily/tc02.sh" check
fi
if [[ ! -e $root ]]; then checkout "$root"; fi
parser "$root"
printf '验收代码 %s\n' "$expected"
exec bash "$root/deploy/daily/tc02.sh" prepare
