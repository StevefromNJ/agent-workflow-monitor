# Agent Workflow Monitor

A zero-dependency, read-only local web dashboard for monitoring multi-agent orchestrator workflows across any Git repository.

## Features
- **Project-Agnostic & Multi-Repo:** Auto-discovers Git repositories under `--scan-root` (or watches explicit `--project` paths) with a live project switcher in the top bar.
- **DAG & Execution Graph:** Parses `## Implementation Tickets` and `### Execution Plan` tables from technical specs (supporting `ARCH-NNN`, `TASK-NNN`, `ENG-NNN`, etc.) and integrates with a repo's `tools/orchestrator/{build_ticket_brief,dispatch}.py` toolkit when present for `Owns`/`Shared edits`, `NEXT WAVE` scheduling, and overlap detection.
- **Watchdog v5.0 / v5.1 Telemetry:** Displays watchdog health, heartbeat latency sparkline, live per-agent elapsed/idle/FS-idle metrics, process tree counts, bridge rescues, and alerts.
- **Live Inspector:** Inspect uncommitted worktree file edits, recent commits, run attempts, live log tails (`/api/log`), and compiled Ticket Context Packets (`/api/brief`).
- **Adaptive Review Stages & Pipeline Status:** Automatically adapts post-implementation milestones (Quality Gates, Visual/Art Review, Code Review, Release Gate) and optional build mirror / DDC indicators to each repository's capabilities.

## Quick Start

Requires Python 3.10+ (standard library only, no `pip install` needed).

```bash
# Auto-discover projects under ~/projects (default)
python3 server.py --port 8765

# Monitor one or more explicit project repositories
python3 server.py --project /path/to/repo-a --project /path/to/repo-b --port 8765

# Scan custom parent directories
python3 server.py --scan-root ~/projects --scan-root ~/work --port 8765
```

Then open **http://localhost:8765** in your browser.

### Environment Variables
- `WORKFLOW_PROJECT_DIR` (or `PROJECT_DIR`): Default project directory if `--project` is omitted.
- `WORKFLOW_SCAN_ROOTS`: Path-separated (`:` on Linux/macOS, `;` on Windows) list of directories to scan for repositories.
- `WORKFLOW_ORCH_DIR`: Override the relative or absolute orchestrator runtime log directory (by default auto-detects `Saved/Logs/orchestrator`, `.orchestrator`, `logs/orchestrator`, or `tmp/orchestrator`).

## API Endpoints
- `GET /api/projects` — List discovered/configured projects and their live watchdog/active counts.
- `GET /api/state?project=<id>&version=<ver>` — Full dashboard snapshot for a project and version.
- `GET /api/log?project=<id>&file=<rel>&tail=220` — Tail of a child agent log inside the project's orchestrator runtime directory.
- `GET /api/brief?project=<id>&file=<rel>` — Compiled Ticket Context Packet markdown.

## Tests

```bash
python3 -m unittest discover -s tests -v
```
