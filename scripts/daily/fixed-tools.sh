# Sourced by the image build test, the offline preflight and the daily container.
# Do not bootstrap tools or consult a host-writable tools directory here.
[[ ${UCM_PREPARED_TOOLS:-} == /opt/ucm-daily-tools ]] || {
  echo 'Expected the fixed daily Docker image with /opt/ucm-daily-tools' >&2
  exit 2
}
source "$UCM_PREPARED_TOOLS/env.sh"
[[ $(command -v node) == "$UCM_PREPARED_TOOLS/node-v24.22.3-linux-arm64/bin/node" &&
   $(node --version) == v24.22.3 ]] || {
  echo 'Expected the image-pinned Node binary' >&2
  exit 2
}
if [[ ${1:-} != script ]]; then
  [[ $(command -v dsh) == "$UCM_PREPARED_TOOLS/dsh/node_modules/.bin/dsh" &&
     $(dsh --version) == 0.2.2-rc.1 ]] || {
    echo 'Expected the image-pinned DSH binary' >&2
    exit 2
  }
fi
wrapt=("$UCM_PREPARED_TOOLS"/wheels/wrapt-1.17.2-*.whl)
[[ ${#wrapt[@]} == 1 && -s ${wrapt[0]} ]] || {
  echo 'Missing or ambiguous offline wrapt dependency' >&2
  exit 2
}
unset wrapt UCM_DSH_BIN
export PIP_NO_INDEX=1 PIP_DISABLE_PIP_VERSION_CHECK=1
