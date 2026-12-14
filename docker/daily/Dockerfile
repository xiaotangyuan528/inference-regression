# Add fixed daily tools to a prepared Ascend vLLM or SGLang engine image.
ARG ENGINE_IMAGE
FROM ${ENGINE_IMAGE}
SHELL ["/bin/bash", "-eo", "pipefail", "-c"]
COPY scripts/restore-daily-tools.sh /tmp/restore-daily-tools.sh
RUN test "$(uname -m)" = aarch64 && test -x /usr/bin/env && \
    python -c 'import platform, sys; assert platform.machine() == "aarch64" and sys.version_info[:2] == (3, 12)' && \
    HARNESS_TOOLS_ROOT=/opt/ucm-daily-tools bash /tmp/restore-daily-tools.sh && \
    source /opt/ucm-daily-tools/env.sh && \
    test "$(node --version)" = v24.22.3 && test "$(dsh --version)" = 0.2.2-rc.1 && \
    python -m pip download --only-binary=:all: --no-deps --dest /opt/ucm-daily-tools/wheels wrapt==1.17.2
ENV UCM_PREPARED_TOOLS=/opt/ucm-daily-tools
LABEL kvclient.daily.node="v24.22.3" kvclient.daily.dsh="0.2.2-rc.1"
