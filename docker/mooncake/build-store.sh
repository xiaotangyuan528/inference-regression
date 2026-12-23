#!/usr/bin/env bash
set -eo pipefail
[[ $1 =~ ^[a-f0-9]{40}$ && $(uname -m) == aarch64 ]]
if [[ -r /usr/local/Ascend/ascend-toolkit/set_env.sh ]]; then
  source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi
set -u
# No device or host driver is mounted at build time. The engine initializes inside the trial.
python -c 'import yaml, importlib.util as u; assert u.find_spec("torch_npu") and u.find_spec("mooncake")'
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
git init -q "$work/src"
git -C "$work/src" remote add origin https://github.com/nrj868/Mooncake.git
git -C "$work/src" -c http.version=HTTP/1.1 fetch --no-tags --depth=1 origin "$1"
git -C "$work/src" checkout --detach FETCH_HEAD
test "$(git -C "$work/src" rev-parse HEAD)" = "$1"
git -C "$work/src" -c http.version=HTTP/1.1 submodule update --depth=1 --init extern/pybind11
test "$(git -C "$work/src/extern/pybind11" rev-parse HEAD)" = "$(git -C "$work/src" rev-parse HEAD:extern/pybind11)"
cmake -S "$work/src" -B "$work/build" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_SHARED_LIBS=ON -DPython3_EXECUTABLE="$(command -v python)" \
  -DUSE_ASCEND_DIRECT=ON -DWITH_STORE_RUST=OFF -DUSE_TENT=OFF -DUSE_ETCD=OFF \
  -DUSE_REDIS=OFF -DYLT_ENABLE_IBV=OFF -DENABLE_DEBUG_SYMBOLS=OFF \
  -DBUILD_UNIT_TESTS=OFF -DBUILD_BENCHMARK=OFF -DBUILD_EXAMPLES=OFF \
  -DCMAKE_POLICY_DEFAULT_CMP0169=OLD -DCMAKE_POLICY_VERSION_MINIMUM=3.5
cmake --build "$work/build" --target mooncake_master store engine --parallel 4
dest=${MC_STAGE_DIR:-$(python -c 'import sysconfig; print(sysconfig.get_path("platlib") + "/mooncake")')}
ext=$(python -c 'import sysconfig; print(sysconfig.get_config_var("EXT_SUFFIX"))')
install -d "$dest/store"
(
  cd "$work/build"
  for file in mooncake-integration/{_store,engine}"$ext" mooncake-common/libasio.so \
    mooncake-common/src/libmooncake_common.so mooncake-transfer-engine/src/libtransfer_engine.so \
    mooncake-transfer-engine/src/transport/ascend_transport/ascend_transport.so \
    mooncake-store/src/{libmooncake_store.so,mooncake_master}; do
    install -m 755 "$file" "$dest/"
    patchelf --set-rpath '$ORIGIN' "$dest/${file##*/}"
  done
)
install -m 644 "$work/src/python/mooncake/"{__init__,buffer_pool}.py "$dest/"
install -m 644 "$work/src/python/mooncake/store/__init__.py" "$dest/store/"
printf '%s\n' "$1" > "$dest/kvclient-mooncake.commit"
