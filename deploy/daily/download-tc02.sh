#!/usr/bin/env bash
# Run on the A2 host. Fetch only this release, never a moving branch or "latest".
set -euo pipefail
umask 077
base='https://github.com/xiaotangyuan528/inference-regression/releases/download/tc02-a2-20261222.3'
case "$#" in
  0) action=install ;;
  1) action=$1 ;;
  *) echo 'Usage: bash download-tc02.sh [--download-only]' >&2; exit 64 ;;
esac
[[ "$action" == install || "$action" == --download-only ]] || exit 64
if [[ "$action" == install && ( $(uname -s) != Linux || $(uname -m) != aarch64 || $EUID != 0 ) ]]; then
  echo '安装需要在 A2 宿主机以 root 运行。仅下载请用 --download-only。' >&2
  exit 2
fi
work=$(mktemp -d "$PWD/tc02-a2.XXXXXXXX")
printf '本次下载目录 %s\n' "$work"
cd "$work"
get=(curl -q --proto '=https' --proto-redir '=https' --fail --location --silent --show-error
     --retry 3 --connect-timeout 20 --max-time 1800)
case ${UCM_DAILY_INSECURE_DOWNLOADS:-0} in
  0)
    if [[ -n ${UCM_CA_BUNDLE:-} ]]; then get+=(--cacert "$UCM_CA_BUNDLE"); fi
    "${get[@]}" --output tc02-a2.tar.sha256 "$base/tc02-a2.tar.sha256" ;;
  1)
    [[ ${UCM_INSTALL_ARCHIVE_SHA256:-} =~ ^[0-9a-f]{64}$ ]] ||
      { echo '跳过证书检查须提供独立可信的 UCM_INSTALL_ARCHIVE_SHA256，或使用已验证的 install.py。' >&2; exit 2; }
    printf '%s  tc02-a2.tar\n' "$UCM_INSTALL_ARCHIVE_SHA256" > tc02-a2.tar.sha256
    get+=(--insecure) ;;
  *) echo 'UCM_DAILY_INSECURE_DOWNLOADS 只接受 0 或 1' >&2; exit 2 ;;
esac
expected=$(cat tc02-a2.tar.sha256)
[[ $expected =~ ^([0-9a-f]{64})[[:blank:]]{2}tc02-a2\.tar$ ]] ||
  { echo '下载到的校验文件格式错误，停止安装。' >&2; exit 2; }
digest=${BASH_REMATCH[1]}
printf '正在下载 TC-02 框架与 ARM64 离线工具包。\n'
"${get[@]}" --output tc02-a2.tar "$base/tc02-a2.tar"
printf '%s  tc02-a2.tar\n' "$digest" | sha256sum -c -
if [[ $action == --download-only ]]; then
  printf '仅下载并校验完成。文件位于 %s\n' "$work"
  exit 0
fi
tar -xf tc02-a2.tar
exec bash tc02-a2/install-tc02.sh
