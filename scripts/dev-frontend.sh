#!/usr/bin/env bash
# Vite dev server on http://127.0.0.1:5173, proxying /api to the backend.
set -euo pipefail
cd "$(dirname "$0")/../frontend"
exec npm run dev -- --host "${VITE_HOST:-127.0.0.1}"
