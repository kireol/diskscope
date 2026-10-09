#!/usr/bin/env bash
# Install backend (Python venv) and frontend (npm) development dependencies.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -x backend/.venv/bin/python ]; then
  if python3 -m venv backend/.venv 2>/dev/null; then
    echo "created backend/.venv with python3 -m venv"
  elif command -v uv >/dev/null; then
    uv venv backend/.venv
  else
    echo "Cannot create a virtualenv: install python3-venv or uv" >&2
    exit 1
  fi
fi
if backend/.venv/bin/python -m pip --version >/dev/null 2>&1; then
  backend/.venv/bin/python -m pip install -q -r backend/requirements-dev.txt
else
  uv pip install -q --python backend/.venv/bin/python -r backend/requirements-dev.txt
fi
(cd frontend && npm ci --no-audit --no-fund)
echo "setup complete"
