#!/usr/bin/env bash
# Linux (e.g. a GPU EC2 with CARLA 0.9.16): start the CARLA runner in the background.
# Settings in runner/runner.env.local (same keys as on Windows), e.g.
#   HANDOFF_API=http://<alb>    HANDOFF_RUNNER_TOKEN=<from Secrets Manager>
#   RUNNER_PYTHON=/opt/handoff/venv/bin/python    CARLA_EXE=/opt/carla/CarlaUE4.sh    RUNNER_NAME=AWS GPU 서버
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
[ -f "$HERE/runner.env.local" ] || { echo "runner/runner.env.local is missing"; exit 1; }
if [ -f "$HERE/runner.pid" ] && kill -0 "$(cat "$HERE/runner.pid")" 2>/dev/null; then echo "runner already running"; exit 0; fi
PY="$(grep -E '^RUNNER_PYTHON=' "$HERE/runner.env.local" | cut -d= -f2- || true)"
[ -n "$PY" ] || PY=python3
mkdir -p "$HERE/logs"
PYTHONIOENCODING=utf-8 nohup "$PY" -u "$HERE/carla_runner.py" > "$HERE/logs/runner.log" 2>&1 &
echo $! > "$HERE/runner.pid"
echo "runner started (pid $!), log: $HERE/logs/runner.log"
