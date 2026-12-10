# syntax=docker/dockerfile:1

FROM node:22-alpine AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim AS runtime
# chdman (CHD), 7-Zip (installed as `7z`) and xdelta3 (patches). All packaged for amd64 and arm64.
RUN apt-get update \
    && apt-get install -y --no-install-recommends mame-tools 7zip xdelta3 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/pyproject.toml ./
COPY backend/romarr ./romarr
RUN pip install --no-cache-dir . && rm -rf /app/romarr /app/build

COPY --from=frontend /src/dist /app/static
COPY docker/entrypoint.sh /entrypoint.sh

ENV ROMARR_STATIC_DIR=/app/static \
    ROMARR_CONFIG_DIR=/config \
    PUID=1000 \
    PGID=1000 \
    UMASK=022 \
    HOME=/config \
    PYTHONUNBUFFERED=1

VOLUME /config
EXPOSE 6464
ENTRYPOINT ["/entrypoint.sh"]
CMD ["romarr", "run"]
