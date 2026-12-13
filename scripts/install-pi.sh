#!/usr/bin/env bash
# Install the /start-agent-monitor-workflow Pi prompt template and skill locally
# into ~/.pi/agent/ so it works from any directory after a laptop reboot.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

PI_AGENT_DIR="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/agent-workflow-monitor"

mkdir -p \
  "${PI_AGENT_DIR}/prompts" \
  "${PI_AGENT_DIR}/skills/start-agent-monitor-workflow" \
  "${CONFIG_DIR}"

cp "${REPO_DIR}/prompts/start-agent-monitor-workflow.md" \
  "${PI_AGENT_DIR}/prompts/start-agent-monitor-workflow.md"

cp "${REPO_DIR}/skills/start-agent-monitor-workflow/SKILL.md" \
  "${PI_AGENT_DIR}/skills/start-agent-monitor-workflow/SKILL.md"

cat > "${CONFIG_DIR}/env" <<EOF
WORKFLOW_MONITOR_DIR="${REPO_DIR}"
WORKFLOW_MONITOR_HOST="${WORKFLOW_MONITOR_HOST:-127.0.0.1}"
WORKFLOW_MONITOR_PORT="${WORKFLOW_MONITOR_PORT:-8765}"
EOF

echo "Installed Pi prompt template: ${PI_AGENT_DIR}/prompts/start-agent-monitor-workflow.md"
echo "Installed Pi skill:           ${PI_AGENT_DIR}/skills/start-agent-monitor-workflow/SKILL.md"
echo "Saved monitor config:         ${CONFIG_DIR}/env"
echo "Run '/reload' in any active Pi session, then use /start-agent-monitor-workflow"
