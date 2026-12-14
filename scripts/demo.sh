#!/usr/bin/env bash
# Local demo: S3 API (moto, unless something is already on :9000), FastAPI, Next.js.
# Docker Compose is the MinIO + Postgres path. This script needs no Docker and no GPU.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
mkdir -p var
export S3_ENDPOINT_URL="${S3_ENDPOINT_URL:-http://127.0.0.1:9000}"
export S3_PUBLIC_ENDPOINT_URL="${S3_PUBLIC_ENDPOINT_URL:-http://127.0.0.1:9000}"
export S3_ACCESS_KEY="${S3_ACCESS_KEY:-silminio}"
export S3_SECRET_KEY="${S3_SECRET_KEY:-silminio-secret}"
export S3_BUCKET="${S3_BUCKET:-sil-capsules}"
export DATABASE_URL="${DATABASE_URL:-sqlite:///./var/demo.db}"

port_open() {
  python3 - "$1" << 'PY'
import socket, sys
port = int(sys.argv[1])
try:
    with socket.create_connection(("127.0.0.1", port), 0.2):
        sys.exit(0)
except OSError:
    sys.exit(1)
PY
}

if ! port_open 9000; then
  echo "S3 API on http://127.0.0.1:9000 (moto). MinIO is the docker compose path."
  python3 -m moto.server -H 127.0.0.1 -p 9000 > var/s3.log 2>&1 &
  echo $! > var/s3.pid
  for _ in $(seq 1 50); do
    port_open 9000 && break
    sleep 0.2
  done
fi

if ! port_open 8000; then
  echo "API on http://127.0.0.1:8000"
  python3 -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 > var/api.log 2>&1 &
  echo $! > var/api.pid
  for _ in $(seq 1 50); do
    port_open 8000 && break
    sleep 0.2
  done
fi

if ! port_open 8088; then
  # The failure-handoff API + worker (workflow-v2 screens). Mock LLM and the Python world unless told otherwise.
  echo "Handoff API on http://127.0.0.1:8088"
  (
    cd pipeline
    HANDOFF_SIM_BACKEND="${HANDOFF_SIM_BACKEND:-python}" python3 -m handoff.cli serve --port 8088 --provider "${LLM_PROVIDER:-mock}"
  ) > var/handoff.log 2>&1 &
  echo $! > var/handoff.pid
  for _ in $(seq 1 50); do
    port_open 8088 && break
    sleep 0.2
  done
fi

if [[ "${START_WEB:-1}" == "1" ]] && ! port_open 3000; then
  echo "UI on http://127.0.0.1:3000"
  (
    cd apps/web
    if [[ ! -d node_modules ]]; then
      npm install
    fi
    npm run dev -- --hostname 127.0.0.1 --port 3000
  ) > var/web.log 2>&1 &
  echo $! > var/web.pid
fi

echo "UI  http://127.0.0.1:3000"
echo "API http://127.0.0.1:8000/health"
echo "Handoff API http://127.0.0.1:8088/health (workflow-v2: test team /runs, dev team /inbox)"
echo "Stop with: kill \$(cat var/*.pid)"
if [[ "${DEMO_FOREGROUND:-0}" == "1" ]]; then
  wait
fi
