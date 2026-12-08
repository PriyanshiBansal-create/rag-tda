#!/usr/bin/env bash
# RAG-SLCM one-click start for macOS / Linux.
set -e
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
if [ ! -x .venv/bin/python ]; then
  command -v "$PY" >/dev/null || { echo "Python 3.10+ not found. Install it first."; exit 1; }
  "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || { echo "Python 3.10+ is required."; exit 1; }
  "$PY" -m venv .venv
fi
if [ ! -f .venv/.installed ]; then
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt || {
    echo "Full install failed; installing without embeddings (keyword search only)."
    .venv/bin/python -m pip install -r requirements-core.txt
  }
  touch .venv/.installed
fi
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env - add your LLM_API_KEY (or set LLM_PROVIDER=mock), then run ./start.sh again."
  exit 0
fi
exec .venv/bin/python run.py --open
