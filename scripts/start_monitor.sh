#!/usr/bin/env bash
# Start, restart, stop, or inspect the local Agent Workflow Monitor server.
# Works from any working directory and safely survives laptop reboots.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
STATE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/agent-workflow-monitor"
PID_FILE="${STATE_DIR}/server.pid"
LOG_FILE="${STATE_DIR}/server.log"

# Optional persisted machine config (~/.config/agent-workflow-monitor/env)
CONFIG_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/agent-workflow-monitor/env"
if [[ -f "${CONFIG_FILE}" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "${CONFIG_FILE}"
  set +a
fi

ACTION="start"
HOST="${WORKFLOW_MONITOR_HOST:-127.0.0.1}"
PORT="${WORKFLOW_MONITOR_PORT:-8765}"
SCAN_ROOT="${WORKFLOW_SCAN_ROOTS:-}"
AGENTS_DIR="${WORKFLOW_AGENTS_DIR:-}"
NO_OPEN=0

if [[ $# -gt 0 ]]; then
  case "$1" in
    start|restart|stop|status)
      ACTION="$1"
      shift
      ;;
  esac
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --scan-root) SCAN_ROOT="$2"; shift 2 ;;
    --agents-dir) AGENTS_DIR="$2"; shift 2 ;;
    --no-open) NO_OPEN=1; shift ;;
    -h|--help)
      echo "Usage: $0 [start|restart|stop|status] [--host 127.0.0.1] [--port 8765] [--scan-root DIR] [--agents-dir DIR] [--no-open]"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

if [[ -z "${SCAN_ROOT}" ]]; then
  for cand in "$(dirname "${REPO_DIR}")" "${HOME}/Projects" "${HOME}/projects"; do
    if [[ -d "${cand}" ]]; then
      SCAN_ROOT="${cand}"
      break
    fi
  done
fi

check_health() {
  python3 - "$PORT" <<'PY' >/dev/null 2>&1
import sys, urllib.request
port = sys.argv[1]
with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/projects", timeout=1.5) as resp:
    sys.exit(0 if resp.status == 200 else 1)
PY
}

find_server_pids() {
  pgrep -f "${REPO_DIR}/server.py" 2>/dev/null || pgrep -f "agent-workflow-monitor/server.py" 2>/dev/null || true
}

stop_monitor() {
  local pids=""
  if [[ -f "${PID_FILE}" ]]; then
    local saved_pid
    saved_pid="$(cat "${PID_FILE}" 2>/dev/null || true)"
    if [[ -n "${saved_pid}" ]] && kill -0 "${saved_pid}" 2>/dev/null; then
      pids="${saved_pid}"
    fi
    rm -f "${PID_FILE}"
  fi
  local found
  found="$(find_server_pids)"
  if [[ -n "${found}" ]]; then
    pids="${pids} ${found}"
  fi
  local stopped=0
  for p in ${pids}; do
    if kill -0 "${p}" 2>/dev/null; then
      kill "${p}" 2>/dev/null || true
      stopped=1
    fi
  done
  if [[ "${stopped}" -eq 1 ]]; then
    sleep 0.5
    for p in ${pids}; do
      if kill -0 "${p}" 2>/dev/null; then
        kill -9 "${p}" 2>/dev/null || true
      fi
    done
    echo "Stopped Agent Workflow Monitor."
  else
    echo "Agent Workflow Monitor was not running."
  fi
}

open_browser() {
  local url="http://localhost:${PORT}"
  if [[ "${NO_OPEN}" -eq 1 ]]; then
    return 0
  fi
  if command -v cmd.exe >/dev/null 2>&1; then
    cmd.exe /c start "" "${url}" < /dev/null >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "${url}" >/dev/null 2>&1 &
  elif command -v open >/dev/null 2>&1; then
    open "${url}" >/dev/null 2>&1 || true
  fi
}

case "${ACTION}" in
  status)
    if check_health; then
      pids="$(find_server_pids | tr '\n' ' ' | xargs || true)"
      echo "RUNNING on http://localhost:${PORT} (pid=${pids:-unknown}, scan-root=${SCAN_ROOT}, log=${LOG_FILE})"
      exit 0
    else
      echo "STOPPED (port ${PORT} not responding)"
      exit 1
    fi
    ;;
  stop)
    stop_monitor
    exit 0
    ;;
  restart)
    stop_monitor
    ;;
  start)
    if check_health; then
      pids="$(find_server_pids | tr '\n' ' ' | xargs || true)"
      echo "Agent Workflow Monitor already running on http://localhost:${PORT} (pid=${pids:-unknown})"
      open_browser
      exit 0
    fi
    ;;
esac

mkdir -p "${STATE_DIR}"
# Strip ephemeral pi-profile instance env vars when launched from inside a Pi session
# so dispatched child agents always resolve the real ~/.pi/agent directory.
if [[ "${PI_CODING_AGENT_DIR:-}" == *"/.pi-profile-switch/instances/"* ]]; then
  unset PI_CODING_AGENT_DIR
fi
unset PI_SESSION_FILE PI_SESSION_ID PI_PROVIDER PI_MODEL PI_REASONING_LEVEL PI_CODING_AGENT AI_AGENT
if [[ "${PATH:-}" == *"/.pi-profile-switch/instances/"* ]]; then
  PATH="$(python3 -c 'import os; print(os.pathsep.join(p for p in os.environ.get("PATH","").split(os.pathsep) if "/.pi-profile-switch/instances/" not in p))')"
  export PATH
fi
SERVER_ARGS=(
  --host "${HOST}"
  --port "${PORT}"
  --scan-root "${SCAN_ROOT}"
)
if [[ -n "${AGENTS_DIR}" ]]; then
  SERVER_ARGS+=(--agents-dir "${AGENTS_DIR}")
fi
nohup python3 "${REPO_DIR}/server.py" \
  "${SERVER_ARGS[@]}" \
  >> "${LOG_FILE}" 2>&1 < /dev/null &
SERVER_PID=$!
echo "${SERVER_PID}" > "${PID_FILE}"
disown 2>/dev/null || true

for _ in $(seq 1 20); do
  if check_health; then
    echo "Started Agent Workflow Monitor on http://localhost:${PORT} (pid=${SERVER_PID}, host=${HOST}, scan-root=${SCAN_ROOT})"
    open_browser
    exit 0
  fi
  sleep 0.25
done

echo "ERROR: Agent Workflow Monitor failed to start on port ${PORT}. Recent log:" >&2
tail -n 20 "${LOG_FILE}" >&2 || true
exit 1
