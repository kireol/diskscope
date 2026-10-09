#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
(cd backend && .venv/bin/ruff check --fix app tests && .venv/bin/ruff format app tests)
(cd frontend && npm run format)
