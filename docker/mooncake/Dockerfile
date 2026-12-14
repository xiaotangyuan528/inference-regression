# Build on an ARM64 Ascend engine image with the Mooncake build prerequisites.
ARG ENGINE_IMAGE
FROM ${ENGINE_IMAGE}
ARG MC_SHA=80cfb69d8e04fc5a1c0c3ddcda628b95fbc1fb1c
SHELL ["/bin/bash", "-eo", "pipefail", "-c"]
COPY build-store.sh /tmp/build-store.sh
RUN bash /tmp/build-store.sh "$MC_SHA"
LABEL kvclient.mooncake.commit="${MC_SHA}"
