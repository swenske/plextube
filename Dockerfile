# syntax=docker/dockerfile:1
ARG PYTHON_IMAGE=python:3.15-slim
ARG DENO_VERSION=2.9.10

# Deno (JavaScript runtime required by yt-dlp for YouTube's player challenges): downloaded on the
# build platform for the target architecture, so this stage is never emulated.
# hadolint ignore=DL3006
FROM --platform=$BUILDPLATFORM ${PYTHON_IMAGE} AS deno
ARG DENO_VERSION
ARG TARGETARCH
# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl unzip ca-certificates \
 && rm -rf /var/lib/apt/lists/*
RUN set -eux; \
    case "$TARGETARCH" in amd64) target=x86_64-unknown-linux-gnu ;; arm64) target=aarch64-unknown-linux-gnu ;; *) echo "unsupported arch $TARGETARCH"; exit 1 ;; esac; \
    curl -fsSL --retry 3 -o /tmp/deno.zip "https://dl.deno.land/release/v${DENO_VERSION}/deno-${target}.zip"; \
    mkdir -p /out && unzip -q /tmp/deno.zip -d /out && chmod 0755 /out/deno

# hadolint ignore=DL3006
FROM ${PYTHON_IMAGE}

# Release metadata (set by CI): the app compares these labels with the registry to detect updates.
ARG VERSION=0.0.0
ARG BUILD_RELEASE=dev
ARG YTDLP_VERSION=
LABEL org.opencontainers.image.title="plextube" \
      org.opencontainers.image.description="YouTube channels and playlists into a Plex TV-show library" \
      org.opencontainers.image.url="https://gitlab.sw-servers.net/swenske/plextube" \
      org.opencontainers.image.source="https://gitlab.sw-servers.net/swenske/plextube" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${VERSION}" \
      io.plextube.build="${BUILD_RELEASE}" \
      io.plextube.ytdlp="${YTDLP_VERSION}"

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLEXTUBE_DATA_DIR=/data \
    PLEXTUBE_MEDIA_DIR=/media \
    PLEXTUBE_LOG_JSON=1 \
    HOME=/data \
    XDG_CACHE_HOME=/data/.cache \
    DENO_DIR=/data/.cache/deno

# upgrade: Debian's security fixes reach the image before the python base image is rebuilt with them
# (trivy fails on them otherwise). BUILD_RELEASE, declared above, changes on every CI build, so this
# layer never comes from the build cache: each build, the weekly one included, takes the latest fixes.
# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get upgrade -y \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl tini gosu \
 && rm -rf /var/lib/apt/lists/*

COPY --from=deno /out/deno /usr/local/bin/deno

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY plextube ./plextube
# BUILD_RELEASE changes on every CI build, so the unpinned yt-dlp is refreshed; CI pins the version it
# measured on PyPI (YTDLP_VERSION) so the label matches what is installed.
RUN echo "${BUILD_RELEASE}" > /app/BUILD_RELEASE \
 && pip install . \
 && if [ -n "${YTDLP_VERSION}" ]; then pip install "yt-dlp[default,curl-cffi]==${YTDLP_VERSION}"; fi \
 # pip and setuptools are build-time tools; their vendored copies (certifi, urllib3, msgpack...) only add
 # CVEs to the image, the application does not need them
 && python -m pip uninstall -y -q setuptools wheel pip \
 && mkdir -p /data /media && chown 1000:1000 /data /media \
 && deno --version \
 && python -c "import yt_dlp, plextube; print('plextube', plextube.__version__, 'yt-dlp', yt_dlp.version.__version__)"

COPY docker/entrypoint.sh /usr/local/bin/plextube-entrypoint
# Starts as root and drops to PUID:PGID (1000:1000) after fixing the mounts' ownership; a compose
# "user:" line skips that and runs the command directly.
VOLUME ["/data", "/media"]
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s --start-period=30s --retries=3 \
  CMD ["curl", "-fsS", "http://127.0.0.1:8080/healthz"]

ENTRYPOINT ["tini", "--", "plextube-entrypoint"]
CMD ["plextube"]
