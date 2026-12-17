#!/usr/bin/env bash
# Start MN2 Limb Daemon head controller on 127.0.0.1
# Usage: bash mn2_limb_daemon/scripts/start.sh [--background]
set -euo pipefail

DAEMON_DIR="$(cd "$(dirname "$0")/.." && pwd)"
REPO_DIR="$(cd "${DAEMON_DIR}/.." && pwd)"
CONFIG="${DAEMON_DIR}/config.json"
BACKGROUND=0

for arg in "$@"; do
  case "$arg" in
    --background|-b) BACKGROUND=1 ;;
  esac
done

if [[ -x "${REPO_DIR}/.venv/bin/python" ]]; then
  PYTHON="${REPO_DIR}/.venv/bin/python"
elif [[ -x "${REPO_DIR}/.venv/Scripts/python.exe" ]]; then
  PYTHON="${REPO_DIR}/.venv/Scripts/python.exe"
else
  PYTHON="${PYTHON:-python3}"
fi

export PYTHONPATH="${REPO_DIR}${PYTHONPATH:+:${PYTHONPATH}}"

if [[ ! -f "${CONFIG}" ]]; then
  "${PYTHON}" -m mn2_limb_daemon --write-example-config --config "${CONFIG}"
fi

PORT="$(${PYTHON} -c "import json; print(json.load(open('${CONFIG}'))['bind_port'])")"
echo "Checking limb durable stores..."
cd "${REPO_DIR}"
"${PYTHON}" -m mn2_limb_daemon heal-stores || echo "  [WARN] heal-stores failed — start may still fail"

echo "Starting MN2 Limb Daemon head..."
echo "  Python: ${PYTHON}"
echo "  Config: ${CONFIG}"
echo "  UI:     http://127.0.0.1:${PORT}/"
if [[ "${BACKGROUND}" -eq 1 ]]; then
  mkdir -p "${DAEMON_DIR}/logs"
  nohup "${PYTHON}" -m mn2_limb_daemon --config "${CONFIG}" \
    >"${DAEMON_DIR}/logs/head.out.log" 2>"${DAEMON_DIR}/logs/head.err.log" &
  echo $! >"${DAEMON_DIR}/head.pid"
  echo "Background PID $(cat "${DAEMON_DIR}/head.pid")"
else
  exec "${PYTHON}" -m mn2_limb_daemon --config "${CONFIG}"
fi
