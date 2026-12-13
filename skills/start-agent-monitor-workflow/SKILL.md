---
name: start-agent-monitor-workflow
description: Start, restart, stop, or check the status of the local Agent Workflow Monitor web dashboard (zunsxl/agent-workflow-monitor). Trigger when the user runs /start-agent-monitor-workflow or asks to start, restart, stop, or bring back up the workflow monitor after a reboot.
---

# Start Agent Workflow Monitor

Bring up, restart, stop, or check the local `agent-workflow-monitor` server (`http://localhost:8765`) so the user can view open GitHub `vX.Y.Z-spec` PRs, pick models, and launch/monitor the `Software Architect → Orchestrator → Execution Pipeline`.

## Locating the script

Resolve `MONITOR_DIR` in order:
1. `$WORKFLOW_MONITOR_DIR` (or `WORKFLOW_MONITOR_DIR` in `~/.config/agent-workflow-monitor/env`)
2. `~/Projects/agent-workflow-monitor`
3. `~/projects/agent-workflow-monitor`
4. The parent of this skill directory if bundled directly inside the repo (`../../scripts/start_monitor.sh`)

## Running the command

Run the bundled lifecycle script in a single bash call:

```bash
bash "<MONITOR_DIR>/scripts/start_monitor.sh" <start|restart|stop|status> [optional flags]
```

Supported flags:
- `--port <N>` (default `8765`)
- `--host <addr>` (default `127.0.0.1`; use `0.0.0.0` only if user explicitly asks for LAN/remote binding)
- `--scan-root <dir>` (defaults to parent directory of `agent-workflow-monitor`, e.g., `~/Projects`)
- `--no-open` (skip auto-opening the browser tab)

## Reporting back

Keep the reply concise:
- Confirm server state (`RUNNING` / `STOPPED`), URL (`http://localhost:<port>`), and PID.
- If running, optionally note how many monitored projects were discovered from `/api/projects`.
