FROM python:3.13-slim

ARG DENO_VERSION=2.9.7
ARG BUILD_RELEASE=dev
LABEL org.opencontainers.image.title="plextube" \
      org.opencontainers.image.source="https://gitlab.sw-servers.net/swenske/plextube" \
      org.opencontainers.image.version="${BUILD_RELEASE}"

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLEXTUBE_DATA_DIR=/data \
    PLEXTUBE_MEDIA_DIR=/media \
    PLEXTUBE_LOG_JSON=1 \
    HOME=/data \
    XDG_CACHE_HOME=/data/.cache \
    DENO_DIR=/data/.cache/deno

# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl unzip tini \
 && rm -rf /var/lib/apt/lists/*

# Deno: JavaScript runtime required by yt-dlp for YouTube's player challenges
RUN set -eux; \
    arch="$(dpkg --print-architecture)"; \
    case "$arch" in amd64) target=x86_64-unknown-linux-gnu ;; arm64) target=aarch64-unknown-linux-gnu ;; *) echo "unsupported arch $arch"; exit 1 ;; esac; \
    curl -fsSL -o /tmp/deno.zip "https://github.com/denoland/deno/releases/download/v${DENO_VERSION}/deno-${target}.zip"; \
    unzip -q /tmp/deno.zip -d /usr/local/bin; rm /tmp/deno.zip; chmod 0755 /usr/local/bin/deno; \
    deno --version

WORKDIR /app
COPY pyproject.toml README.md ./
COPY plextube ./plextube
# BUILD_RELEASE changes every CI build so the (unpinned) yt-dlp is refreshed
RUN echo "${BUILD_RELEASE}" > /app/BUILD_RELEASE && pip install . \
 && mkdir -p /data /media && chown 1000:1000 /data /media \
 && python -c "import yt_dlp; print('yt-dlp', yt_dlp.version.__version__)"

USER 1000:1000
VOLUME ["/data", "/media"]
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s --start-period=30s --retries=3 \
  CMD ["curl", "-fsS", "http://127.0.0.1:8080/healthz"]

ENTRYPOINT ["tini", "--"]
CMD ["plextube"]
