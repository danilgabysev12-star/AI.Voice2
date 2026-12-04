#!/usr/bin/env bash
# AI.Voice — one-click local start (Linux / macOS)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$ROOT/.venv/bin/python"

if [ ! -x "$PYTHON" ]; then
  if [ -x "$ROOT/../.venv/bin/python" ]; then
    PYTHON="$ROOT/../.venv/bin/python"
  else
    echo "Creating .venv ..."
    python3 -m venv "$ROOT/.venv"
    PYTHON="$ROOT/.venv/bin/python"
    "$PYTHON" -m pip install --index-url https://pypi.org/simple --upgrade pip
    "$PYTHON" -m pip install --index-url https://pypi.org/simple -r "$ROOT/requirements.txt"
  fi
fi

echo ""
echo "  AI.Voice by AI.Voice"
echo "  http://127.0.0.1:8000"
echo "  Stop: Ctrl+C"
echo ""

export PYTHONPATH="$ROOT/backend"
exec "$PYTHON" -m uvicorn app.main:app --app-dir "$ROOT/backend" --host 0.0.0.0 --port 8000
