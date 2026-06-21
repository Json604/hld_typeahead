#!/usr/bin/env bash
# One-command local run: set up env, ingest the dataset if needed, start the server.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
  echo "[run] creating virtualenv"
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q -r requirements.txt

if [ ! -f data/typeahead.db ]; then
  echo "[run] no database found — ingesting dataset"
  python scripts/ingest_dataset.py
fi

echo "[run] starting server on http://localhost:8000"
exec uvicorn app.main:app --port 8000
