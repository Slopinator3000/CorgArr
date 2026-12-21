# Build context is the repository root:  docker build -f docker/Dockerfile .

FROM node:22-alpine AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# The Suwayomi image supplies the JRE and the server jar. CorgArr runs it headless
# next to itself: bound to 127.0.0.1, WebUI off, no port published.
FROM ghcr.io/suwayomi/suwayomi-server:stable
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv libarchive-tools unrar unar \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv /opt/venv
COPY backend/pyproject.toml /app/backend/pyproject.toml
COPY backend/corgarr /app/backend/corgarr
RUN /opt/venv/bin/pip install --no-cache-dir /app/backend
COPY --from=ui /ui/dist /app/static
COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh \
    && mkdir -p /config /library /downloads \
    && chown suwayomi:suwayomi /config /library

ENV CORGARR_CONFIG_DIR=/config \
    CORGARR_LIBRARY_DIR=/library \
    CORGARR_STATIC_DIR=/app/static \
    CORGARR_EMBEDDED_SUWAYOMI=true
EXPOSE 8787
VOLUME ["/config", "/library"]
# The entrypoint starts as root only to fix /config ownership, then drops to PUID:PGID.
USER root
ENTRYPOINT ["tini", "--", "/entrypoint.sh"]
