#!/usr/bin/env bash
# Prepare standalone trial images from the verified A5 release without starting inference.
set -euo pipefail
umask 077

base=https://github.com/xiaotangyuan528/inference-regression/releases/download/tc03-05-a5-20261225.6
manifest_sha=74ce83efb6997c7e3ab442c83b27941e1fded76e51a664fd430906886c8e3531
tools_sha=a275d40ded5ff1ab916a68bc73137affa4188c38731e282b2ffed89db080ea01
if (( $# == 0 )); then
    echo "Usage: bash prepare-trial-images.sh tc05 tc04" >&2
    exit 2
fi
for name in "$@"; do
    [[ $name =~ ^tc[0-9]+$ ]] || { echo "Invalid trial name" >&2; exit 2; }
done
root=${UCM_DOCKER_WORK_ROOT:-/home/kvclient-daily}
[[ $root == /* && $root != / && $(realpath -m -- "$root/packages") == "$root/packages" &&
   $(realpath -m -- "$root/cache/images") == "$root/cache/images" ]] || exit 2
mkdir -p -m 700 -- "$root/packages" "$root/cache/images"
work=$(mktemp -d "$root/packages/images.XXXXXXXX")
cd "$work"
echo "IMAGE_WORK=$work"
export http_proxy="${http_proxy:-${https_proxy:-}}"
ca=()
if [[ -n ${UCM_CA_BUNDLE:-} ]]; then ca=(--cacert "$UCM_CA_BUNDLE"); fi

fetch_trial_file() {
    curl -q -fLsS "${ca[@]}" --proto '=https' --proto-redir '=https' --connect-timeout 15 \
        --max-time 180 --retry 3 -o "$1" "$base/$1"
}

fetch_trial_file SHA256SUMS
echo "$manifest_sha  SHA256SUMS" | sha256sum -c -
prepare_trial_image() {
    local name=$1 kit=run-$1.pyz file image
    local -a args=()
    echo "BUILD=$name"
    fetch_trial_file "$kit" || return 2
    awk -v kit="$kit" '$2 == kit {print}' SHA256SUMS | sha256sum -c - || return 2
    for file in "${TRIAL_TOOLS_ARCHIVE:-}" "$work"/tc*-a5.*/tools.tar; do
        if [[ -s $file ]] && echo "$tools_sha  $file" | sha256sum -c -; then
            args=(--tools-archive "$file")
            break
        fi
    done
    /usr/bin/python3 -I -B -u "$kit" --prepare-image --work-root "$work" \
        --image-cache "$root/cache/images" "${args[@]}" 2>&1 | tee "$name.log" || return 2
    grep -q '^IMAGE_READY=1 ' "$name.log" || return 2
    image=$(sed -n 's/^TRIAL_IMAGE=//p' "$name.log")
    [[ $image =~ ^sha256:[a-f0-9]{64}$ ]] || return 2
    echo "$name $image" | tee -a images.txt
}

rc=0
for name in "$@"; do
    if ! prepare_trial_image "$name"; then
        echo "BUILD_FAILED=$name" >&2
        rc=2
    fi
done
echo "IMAGE_WORK=$work"
exit "$rc"
