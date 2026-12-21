# Add fixed daily tools to a prepared Ascend vLLM or SGLang engine image.
ARG ENGINE_IMAGE
FROM ${ENGINE_IMAGE}
ARG NODE_VERSION
ARG DSH_VERSION
ARG WRAPT_VERSION
ARG ASCEND_SWIGLU_FIX=0
SHELL ["/bin/bash", "-eo", "pipefail", "-c"]
COPY scripts/daily/toolchain.py scripts/daily/toolchain.json /tmp/daily/
COPY scripts/restore-daily-tools.sh /tmp/restore-daily-tools.sh
RUN test "$(uname -m)" = aarch64 && test -x /usr/bin/env && \
    python -c 'import platform, sys; assert platform.machine() == "aarch64" and sys.version_info[:2] == (3, 12)' && \
    HARNESS_TOOLS_ROOT=/opt/ucm-daily-tools bash /tmp/restore-daily-tools.sh && \
    source /opt/ucm-daily-tools/env.sh && \
    test "$(node --version)" = "$NODE_VERSION" && test "$(dsh --version)" = "$DSH_VERSION" && \
    python -m pip download --only-binary=:all: --no-deps --dest /opt/ucm-daily-tools/wheels "wrapt==$WRAPT_VERSION"
ENV UCM_PREPARED_TOOLS=/opt/ucm-daily-tools
COPY docker/daily/ascend_swiglu.py /opt/ucm-daily-tools/ascend_swiglu.py
RUN if [[ "$ASCEND_SWIGLU_FIX" == 1 ]]; then python3 /opt/ucm-daily-tools/ascend_swiglu.py --inside-image; fi
LABEL kvclient.daily.node="${NODE_VERSION}" kvclient.daily.dsh="${DSH_VERSION}"
