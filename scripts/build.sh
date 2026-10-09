#!/usr/bin/env bash
# Build the frontend and place it where the backend serves it (backend/app/static).
set -euo pipefail
cd "$(dirname "$0")/.."
(cd frontend && npm run build)
rm -rf backend/app/static
cp -r frontend/dist backend/app/static
echo "built: run 'cd backend && .venv/bin/python -m app.cli serve'"
