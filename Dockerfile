# syntax=docker/dockerfile:1

# ---- frontend build ---------------------------------------------------------
FROM node:24-alpine AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- runtime ----------------------------------------------------------------
# Debian trixie base: ships SQLite >= 3.45 (FTS5 trigram with remove_diacritics).
FROM python:3.13-slim-trixie AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DISKSCOPE_DATA_DIR=/data \
    DISKSCOPE_STATIC_DIR=/app/static \
    DISKSCOPE_ROOTS_DIR=/roots \
    DISKSCOPE_ALLOWED_ROOT_PREFIXES=/roots \
    DISKSCOPE_HOST=0.0.0.0 \
    DISKSCOPE_PORT=8080

# Unprivileged runtime user. Override the UID/GID with `user:` in compose if
# your files are owned by a different account (see README).
RUN groupadd --system --gid 1000 diskscope \
 && useradd --system --uid 1000 --gid 1000 --home-dir /app --shell /usr/sbin/nologin diskscope

WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install -r requirements.txt
COPY backend/app ./app
COPY --from=frontend /src/dist ./static
RUN mkdir -p /data /roots && chown diskscope:diskscope /data \
 && python -c "import sqlite3; v=sqlite3.sqlite_version_info; assert v >= (3, 34), v; print('sqlite', sqlite3.sqlite_version)"

USER diskscope
VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/health', timeout=4)" || exit 1

CMD ["python", "-m", "app.cli", "serve"]
