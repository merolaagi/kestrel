#!/usr/bin/env bash
# Start Kestrel: creates the virtualenv on first run, installs dependencies when requirements change,
# applies database migrations, seeds the owner (and demo data if enabled), then serves.
set -euo pipefail
cd "$(dirname "$0")"

PY=${PYTHON:-python3}
if [ ! -d .venv ]; then
  "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || { echo "Kestrel needs Python 3.10+"; exit 1; }
  "$PY" -m venv .venv
fi
source .venv/bin/activate

mkdir -p data
REQ_HASH=$(shasum requirements.txt | cut -d' ' -f1)
if [ "$(cat data/.req_hash 2>/dev/null || true)" != "$REQ_HASH" ]; then
  pip install -q --upgrade pip
  pip install -q -r requirements.txt
  echo "$REQ_HASH" > data/.req_hash
fi

[ -f .env ] || cp .env.example .env
set -a; source .env; set +a

HOST=${KESTREL_HOST:-127.0.0.1}
PORT=${KESTREL_PORT:-8740}

if lsof -ti tcp:"$PORT" >/dev/null 2>&1; then
  echo "Stopping the process already on port $PORT"
  lsof -ti tcp:"$PORT" | xargs kill 2>/dev/null || true
  for i in 1 2 3 4 5 6 7 8 9 10; do lsof -ti tcp:"$PORT" >/dev/null 2>&1 || break; sleep 1; done
  lsof -ti tcp:"$PORT" | xargs kill -9 2>/dev/null || true
fi

echo "Kestrel $(cat VERSION) on http://$HOST:$PORT"
echo "First visit? Open the site to create the owner account."
exec uvicorn app.main:app --host "$HOST" --port "$PORT" --timeout-graceful-shutdown 8 --proxy-headers --forwarded-allow-ips="127.0.0.1" --no-server-header
