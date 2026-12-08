#!/usr/bin/env bash
# Start MN2 Limb Daemon head controller on 127.0.0.1
# Usage: bash mn2_limb_daemon/scripts/start.sh [--background]
set -euo pipefail

DAEMON_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO_ROOT="$(cd "${DAEMON_ROOT}/.." && pwd)"
CONFIG="${DAEMON_ROOT}/config.json"
BACKGROUND=0

for arg in "$@"; do
  case "$arg" in
    --background|-b) BACKGROUND=1 ;;
  esac
done

if [[ -x "${REPO_ROOT}/.venv/bin/python" ]]; then
  PYTHON="${REPO_ROOT}/.venv/bin/python"
elif [[ -x "${REPO_ROOT}/.venv/Scripts/python.exe" ]]; then
  PYTHON="${REPO_ROOT}/.venv/Scripts/python.exe"
else
  PYTHON="${PYTHON:-python3}"
fi

export PYTHONPATH="${REPO_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"

if [[ ! -f "${CONFIG}" ]]; then
  "${PYTHON}" -m mn2_limb_daemon --write-example-config --config "${CONFIG}"
fi

PORT="$(${PYTHON} -c "import json; print(json.load(open('${CONFIG}'))['bind_port'])")"
echo "Starting MN2 Limb Daemon head..."
echo "  Python: ${PYTHON}"
echo "  Config: ${CONFIG}"
echo "  UI:     http://127.0.0.1:${PORT}/"

cd "${REPO_ROOT}"
if [[ "${BACKGROUND}" -eq 1 ]]; then
  mkdir -p "${DAEMON_ROOT}/logs"
  nohup "${PYTHON}" -m mn2_limb_daemon --config "${CONFIG}" \
    >"${DAEMON_ROOT}/logs/head.out.log" 2>"${DAEMON_ROOT}/logs/head.err.log" &
  echo $! >"${DAEMON_ROOT}/head.pid"
  echo "Background PID $(cat "${DAEMON_ROOT}/head.pid")"
else
  exec "${PYTHON}" -m mn2_limb_daemon --config "${CONFIG}"
fi
