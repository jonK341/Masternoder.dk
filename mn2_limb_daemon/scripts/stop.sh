#!/usr/bin/env bash
# Stop MN2 Limb Daemon head controller
set -euo pipefail

DAEMON_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CONFIG="${DAEMON_ROOT}/config.json"
PID_FILE="${DAEMON_ROOT}/head.pid"
PORT=8765

if [[ -f "${CONFIG}" ]]; then
  PORT="$(python3 -c "import json; print(json.load(open('${CONFIG}'))['bind_port'])" 2>/dev/null || echo 8765)"
fi

curl -s -X POST "http://127.0.0.1:${PORT}/api/stop" \
  -H "Content-Type: application/json" \
  -d '{}' >/dev/null 2>&1 || true
echo "Stop requested via http://127.0.0.1:${PORT}/api/stop"

if [[ -f "${PID_FILE}" ]]; then
  PID="$(cat "${PID_FILE}" || true)"
  if [[ -n "${PID}" ]] && kill -0 "${PID}" 2>/dev/null; then
    kill "${PID}" 2>/dev/null || true
    echo "Killed PID ${PID}"
  fi
  rm -f "${PID_FILE}"
fi
