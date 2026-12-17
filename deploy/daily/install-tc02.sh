#!/usr/bin/env bash
# Run from the trusted transfer kit after verifying its SHA-256. Never edit a previous checkout.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
kit=$(pwd -P)
root=/opt/inference-regression
[[ $(uname -s) == Linux && $(uname -m) == aarch64 && $EUID == 0 ]] ||
  { echo '请在 Linux ARM64 的 A2 宿主机上以 root 运行。' >&2; exit 2; }
sha256sum -c SHA256SUMS
for command in git docker systemd-run systemctl npu-smi journalctl; do
  command -v "$command" >/dev/null || { echo "找不到 $command" >&2; exit 2; }
done
/usr/bin/python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else "需要 /usr/bin/python3 3.10 或更新版本")'
test -d /run/systemd/system || { echo '需要宿主机 systemd' >&2; exit 2; }
expected=$(cat framework-commit.txt)
[[ $expected =~ ^[0-9a-f]{40}$ && ! -L $root ]] || exit 2
if [[ ! -e $root ]]; then
  git clone --no-local --single-branch --branch codex/kvclient-case-suites "$kit/framework.bundle" "$root"
fi
if [[ $(git -C "$root" rev-parse HEAD) != "$expected" || -n $(git -C "$root" status --porcelain) ]]; then
  echo "保留 $root 的现有工作。请在核对并备份后部署 $expected。" >&2
  exit 2
fi
[[ ! -L "$root/.daily-deps" ]] || exit 2
install -d -m 700 "$root/.daily-deps"
install -m 600 "$kit/pyyaml.zip" "$root/.daily-deps/pyyaml.zip"
printf '验收代码 %s\n' "$expected"
if [[ ! -e /etc/ucm-daily/nightly.json ]]; then
  if [[ -z ${UCM_MODEL:-} ]]; then
    read -r -p 'MiniMax-M2.7 FP8 权重完整目录  ' UCM_MODEL
  fi
  export UCM_MODEL
  [[ $UCM_MODEL == /* && -s $UCM_MODEL/config.json ]] || { echo '请检查模型目录' >&2; exit 2; }
  if [[ -z ${UCM_DAILY_IMAGE:-} && -z ${ENGINE_IMAGE:-} ]]; then
    read -r -p '已跑通 FP8 推理的本地基础镜像 ID 或名称  ' base
    [[ -n $base && $base != -* ]] || exit 2
    ENGINE_IMAGE=$(docker image inspect "$base" --format '{{.Id}}')
    export ENGINE_IMAGE
  fi
  export UCM_DAILY_TOOLS_DIR="$kit/tools"
  printf '模型目录 %s\n当前输入镜像 %s\n' "$UCM_MODEL" "${UCM_DAILY_IMAGE:-$ENGINE_IMAGE}"
fi
exec bash "$root/deploy/daily/tc02.sh" prepare
