#!/usr/bin/env bash
# Backend with auto-reload on http://127.0.0.1:8080 (API at /api/v1, OpenAPI schema at /api/openapi.json).
set -euo pipefail
cd "$(dirname "$0")/../backend"
export DISKSCOPE_DATA_DIR="${DISKSCOPE_DATA_DIR:-../data}"
export DISKSCOPE_LOG_FORMAT="${DISKSCOPE_LOG_FORMAT:-text}"
# Seed a root for development if none configured (first start only).
export DISKSCOPE_ROOTS="${DISKSCOPE_ROOTS:-Home=$HOME}"
exec .venv/bin/python -m uvicorn app.main:create_app --factory --reload \
  --host "${DISKSCOPE_HOST:-127.0.0.1}" --port "${DISKSCOPE_PORT:-8080}"
