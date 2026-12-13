---
description: Start, restart, stop, or check status of the local Agent Workflow Monitor dashboard
argument-hint: "[start|restart|stop|status] [--port 8765] [--host 127.0.0.1] [--no-open]"
---
Manage the local `agent-workflow-monitor` web server using `scripts/start_monitor.sh` from the user's `agent-workflow-monitor` checkout (resolve via `$WORKFLOW_MONITOR_DIR`, `~/.config/agent-workflow-monitor/env`, `~/Projects/agent-workflow-monitor`, or `~/projects/agent-workflow-monitor`).

Run this exact command with the requested action/flags (default action is `start` when no arguments are given):
`bash <monitor-dir>/scripts/start_monitor.sh ${@:-start}`

Report the running URL (`http://localhost:<port>`), PID, and whether any open GitHub `vX.Y.Z-spec` PRs are currently detected by querying `http://127.0.0.1:<port>/api/projects` (keep the response brief).
