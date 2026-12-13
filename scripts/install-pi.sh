#!/usr/bin/env bash
# Install the /start-agent-monitor-workflow Pi prompt template and skill locally
# into ~/.pi/agent/ so it works from any directory after a laptop reboot.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

PERSISTENT_PI_DIR="${HOME}/.pi/agent"
ACTIVE_PI_DIR="${PI_CODING_AGENT_DIR:-}"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/agent-workflow-monitor"

install_into() {
  local target_dir="$1"
  mkdir -p \
    "${target_dir}/prompts" \
    "${target_dir}/skills/start-agent-monitor-workflow"
  cp "${REPO_DIR}/prompts/start-agent-monitor-workflow.md" \
    "${target_dir}/prompts/start-agent-monitor-workflow.md"
  cp "${REPO_DIR}/skills/start-agent-monitor-workflow/SKILL.md" \
    "${target_dir}/skills/start-agent-monitor-workflow/SKILL.md"
  echo "Installed Pi prompt & skill into: ${target_dir}"
}

mkdir -p "${CONFIG_DIR}"
install_into "${PERSISTENT_PI_DIR}"
if [[ -n "${ACTIVE_PI_DIR}" && "${ACTIVE_PI_DIR}" != "${PERSISTENT_PI_DIR}" && -d "${ACTIVE_PI_DIR}" ]]; then
  install_into "${ACTIVE_PI_DIR}"
fi

cat > "${CONFIG_DIR}/env" <<EOF
WORKFLOW_MONITOR_DIR="${REPO_DIR}"
WORKFLOW_MONITOR_HOST="${WORKFLOW_MONITOR_HOST:-127.0.0.1}"
WORKFLOW_MONITOR_PORT="${WORKFLOW_MONITOR_PORT:-8765}"
EOF

echo "Saved monitor config: ${CONFIG_DIR}/env"
echo "Run '/reload' in any active Pi session, then use /start-agent-monitor-workflow"
