#!/usr/bin/env bash
# Expose local Agent Workflow Monitor (127.0.0.1:8765) privately over HTTPS to your
# phone and other devices using `tailscale serve` (works with Windows or Linux Tailscale).
set -euo pipefail

PORT="${WORKFLOW_MONITOR_PORT:-8765}"
ACTION="${1:-on}"

find_tailscale() {
  if command -v tailscale >/dev/null 2>&1; then
    echo "tailscale"
    return 0
  fi
  for win_bin in \
    "/mnt/c/Program Files/Tailscale/tailscale.exe" \
    "/mnt/c/Program Files (x86)/Tailscale/tailscale.exe"; do
    if [[ -x "${win_bin}" || -f "${win_bin}" ]]; then
      echo "${win_bin}"
      return 0
    fi
  done
  return 1
}

TS_BIN="$(find_tailscale || true)"
if [[ -z "${TS_BIN}" ]]; then
  cat >&2 <<'EOF'
Tailscale is not installed yet.
Install on Windows (recommended for WSL2):
  winget install Tailscale.Tailscale
Or download from https://tailscale.com/download (and install the Tailscale app on your phone).
Sign into the same account on both devices, then re-run:
  bash scripts/tailscale_setup.sh
EOF
  exit 1
fi

case "${ACTION}" in
  off|stop)
    "${TS_BIN}" serve reset < /dev/null
    echo "Disabled Tailscale Serve."
    ;;
  status)
    "${TS_BIN}" serve status < /dev/null
    ;;
  on|start)
    "${TS_BIN}" serve --bg "http://127.0.0.1:${PORT}" < /dev/null
    echo ""
    "${TS_BIN}" serve status < /dev/null
    ;;
  *)
    echo "Usage: $0 [on|off|status]" >&2
    exit 2
    ;;
esac
