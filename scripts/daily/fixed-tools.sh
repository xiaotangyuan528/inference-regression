# Sourced by the image build test, the offline preflight and the daily container.
# Do not bootstrap tools or consult a host-writable tools directory here.
[[ ${UCM_PREPARED_TOOLS:-} == /opt/ucm-daily-tools ]] || {
  echo 'Expected the fixed daily Docker image with /opt/ucm-daily-tools' >&2
  exit 2
}
# The isolated docker run probe receives trusted versions inline and has no repository mount.
if [[ -n ${BASH_SOURCE[0]:-} ]]; then
  daily_tool_pins=$(python "$(dirname "${BASH_SOURCE[0]}")/toolchain.py")
fi
read -r node_pin dsh_pin wrapt_pin <<<"${daily_tool_pins:?Missing daily tool pins}"
source "$UCM_PREPARED_TOOLS/env.sh"
[[ $(command -v node) == "$UCM_PREPARED_TOOLS/node-$node_pin-linux-arm64/bin/node" &&
   $(node --version) == "$node_pin" ]] || {
  echo 'Expected the image-pinned Node binary' >&2
  exit 2
}
if [[ ${1:-} != script ]]; then
  [[ $(command -v dsh) == "$UCM_PREPARED_TOOLS/dsh/node_modules/.bin/dsh" &&
     $(dsh --version) == "$dsh_pin" ]] || {
    echo 'Expected the image-pinned DSH binary' >&2
    exit 2
  }
fi
wrapt=("$UCM_PREPARED_TOOLS"/wheels/wrapt-"$wrapt_pin"-*.whl)
[[ ${#wrapt[@]} == 1 && -s ${wrapt[0]} ]] || {
  echo 'Missing or ambiguous offline wrapt dependency' >&2
  exit 2
}
unset wrapt UCM_DSH_BIN daily_tool_pins node_pin dsh_pin wrapt_pin
export PIP_NO_INDEX=1 PIP_DISABLE_PIP_VERSION_CHECK=1
