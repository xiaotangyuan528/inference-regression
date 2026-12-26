#!/usr/bin/env bash
# A5 trial images are Ubuntu-based. Keep build traffic and trust roots out of the final image.
set -euo pipefail
[[ $1 =~ ^[a-f0-9]{40}$ && $(uname -m) == aarch64 ]]
command -v apt-get >/dev/null || { echo 'Expected a pinned Ubuntu engine base' >&2; exit 2; }
stage=/opt/store-stage
mkdir -p "$stage/packages/partial" "$stage/store"
if [[ -s /tmp/roots.pem ]]; then
  cat /etc/ssl/certs/ca-certificates.crt /tmp/roots.pem > /tmp/store-ca.pem
  export GIT_SSL_CAINFO=/tmp/store-ca.pem CMAKE_TLS_CAINFO=/tmp/store-ca.pem SSL_CERT_FILE=/tmp/store-ca.pem
  printf 'Acquire::https::CaInfo "/tmp/store-ca.pem";\n' > /etc/apt/apt.conf.d/99store-cert
fi
export DEBIAN_FRONTEND=noninteractive GIT_TERMINAL_PROMPT=0
deps=(build-essential cmake ninja-build pkg-config git ca-certificates patchelf
      libyaml-cpp-dev libgflags-dev libgoogle-glog-dev libjsoncpp-dev libboost-dev
      libcurl4-openssl-dev libssl-dev zlib1g-dev libzstd-dev libxxhash-dev libunwind-dev libnuma-dev)
if ! dpkg-query -W -f='${Status}' shca-tools 2>/dev/null | grep -q 'install ok installed'; then
  deps+=(libibverbs-dev librdmacm-dev)
fi
missing=()
for package in "${deps[@]}"; do
  if ! dpkg-query -W -f='${Status}' "$package" 2>/dev/null | grep -q 'install ok installed'; then
    missing+=("$package")
  fi
done
if (( ${#missing[@]} )); then
  apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update
  apt-get -o Acquire::Retries=3 -o Dir::Cache::archives="$stage/packages" \
          install -y --download-only --no-install-recommends "${missing[@]}"
  # APT --no-download may reject local .debs outside its own cache. The previous
  # step has already resolved and downloaded the complete dependency set.
  dpkg --install "$stage"/packages/*.deb
fi
export MC_STAGE_DIR="$stage/store"
bash /tmp/build-store.sh "$1"
