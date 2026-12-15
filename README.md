# Agent Workflow Monitor

A zero-dependency local web dashboard and autonomous pipeline control plane for multi-agent orchestrator workflows across any Git repository.

## Features
- **Project-Agnostic & GitHub Owner Discovery:** Auto-discovers **all** non-archived GitHub repositories under your authenticated GitHub account (or `--github-owner <user>` / `WORKFLOW_GITHUB_OWNER`) alongside local checkouts under `--scan-root`, with a persistent project switcher in the top bar and one-click **Clone Locally** for remote-only repos.
- **GitHub Open-PR Version Selector & Spec PR Watcher:** For GitHub repositories, tracks versions strictly from **open** remote GitHub PRs (`gh pr list --state open`) rather than closed PRs or local branches/files, surfaces open `vX.Y.Z-spec` PRs with `## Workflow Model Overrides` parsed from `docs/specs/vX.Y.Z.md` (reverting unset roles to repo defaults), populates live provider/model/thinking dropdowns from `pi --list-models`, and provides one-click **Start Pipeline** / **Stop Pipeline** controls.
- **Unified End-to-End Pipeline Graph:** Visualizes `Product Manager (PR Detect + Cold Review + Quality Gates) → Software Architect → Orchestrator → Execution Pipeline (ARCH-NNN / TASK-NNN DAG) → Stage 1 Gates & Visual Review → Stage 2 Code Review → Release Gate`.
- **External Overseer Observer (`overseer`):** Sits outside the pipeline DAG (default `opencode-go/deepseek-v4.1-flash`, DeepSeek V4.1 Flash 1214). Automatically wakes when Product Manager grabs a PR, stays awake on a lightweight zero-token monitor heartbeat triggering event-driven inspection turns only on anomalies/check-ins, performs strictly control-plane recovery (spawning a higher-capable Escalation Remediator agent for infra/merge/remediation blockers), and sleeps only after `RELEASE-LOCK` finishes **and** GitHub confirms the PR is merged.
- **Watchdog v5.0 / v5.1 Telemetry:** Displays watchdog health, heartbeat latency sparkline, live per-agent elapsed/idle/FS-idle metrics, process tree counts, bridge rescues, and alerts.
- **Live Inspector:** Inspect uncommitted worktree file edits, recent commits, run attempts, live log tails (`/api/log`), and compiled Ticket Context Packets (`/api/brief`).
- **Localhost & CSRF Hardened:** Binds `127.0.0.1` by default and protects mutating `POST` pipeline endpoints with per-process CSRF tokens and `Origin` checks.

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
- `GET /api/state?project=<id>&version=<ver>` — Full dashboard snapshot for a project and version (including pre-execution `Product Manager → Software Architect → Orchestrator` stages when enabled).
- `GET /api/github/prs?project=<id>&refresh=0|1` — Poll GitHub for open `vX.Y.Z-spec` PRs and parse product-spec model overrides.
- `GET /api/models?project=<id>` — Live provider/model catalog (`pi --list-models`) and per-role defaults.
- `GET /api/usage?project=<id>&refresh=0|1` — Live provider quota usage bars (OpenAI Codex + Antigravity Claude/Gemini pools with reset countdowns, server-side OAuth only) and local system resource bars (CPU, RAM, GPU/VRAM, Disk).
- `POST /api/pipeline/start` *(requires `X-CSRF-Token`)* — Launch `tools/orchestrator/pipeline.py run` (`Software Architect → Orchestrator`).
- `POST /api/pipeline/stop` *(requires `X-CSRF-Token`)* — Stop an active pipeline run cleanly.
- `POST /api/pipeline/overrides` *(requires `X-CSRF-Token`)* — Persist per-role model overrides (`run-overrides.json`).
- `POST /api/stage/action` *(requires `X-CSRF-Token`)* — Execute `start`, `stop`, or `resume` on an individual pipeline stage (preserving worktree progress on stop/resume for mid-run model switches).
- `GET /api/automation` / `POST /api/automation` *(requires `X-CSRF-Token`)* — Inspect or toggle **Auto-Start PRs** (off by default on launch; when enabled, automatically starts `Software Architect → Orchestrator` whenever a brand-new open `vX.Y.Z-spec` PR is detected on GitHub).
- `GET /api/overseer?project=<id>&version=<ver>` / `POST /api/overseer/action` *(requires `X-CSRF-Token`)* — Inspect or control the external **Overseer** pipeline observer (`wake`, `sleep`, `check`, `stop`, `reset`).
- `GET /api/pm-chat?project=<id>` / `POST /api/pm-chat/{send,stop,reset}` *(requires `X-CSRF-Token`)* — Interactive multi-turn chat with `agents/product-manager.md` (with inline look-lock image galleries + PDF links).
- `GET /api/log?project=<id>&file=<rel>&tail=220` — Tail of a child agent log inside the project's orchestrator runtime directory.
- `GET /api/brief?project=<id>&file=<rel>` — Compiled Ticket Context Packet markdown.

## Pi.dev Integration (`/start-agent-monitor-workflow`)

This repository ships both a Pi prompt template (`/start-agent-monitor-workflow`) and an Agent Skill (`/skill:start-agent-monitor-workflow`) so you can bring the monitor back up from any Pi session after a reboot.

```bash
# Install into ~/.pi/agent/{prompts,skills} from a local clone
./scripts/install-pi.sh

# Or install directly as a Pi package on any machine
pi install git:github.com/zunsxl/agent-workflow-monitor
```

Then run `/reload` in an active Pi session and use:
- `/start-agent-monitor-workflow` — Start the monitor on `http://localhost:8765` (if not already running) and open the browser
- `/start-agent-monitor-workflow restart` — Restart the server to pick up code updates
- `/start-agent-monitor-workflow status` — Check health and PID
- `/start-agent-monitor-workflow stop` — Stop the background server

## Mobile / Phone Access via Tailscale

1. Install **Tailscale** on your PC (`winget install Tailscale.Tailscale` on Windows, or via https://tailscale.com/download) and on your phone (iOS/Android), signing into the same account.
2. Start the monitor locally (`./scripts/start_monitor.sh`) and expose it privately over HTTPS to your tailnet:
   ```bash
   ./scripts/tailscale_setup.sh        # runs: tailscale serve --bg http://127.0.0.1:8765
   ./scripts/tailscale_setup.sh status # prints your private https://<pc>.<tailnet>.ts.net URL
   ./scripts/tailscale_setup.sh off    # turns off Tailscale Serve
   ```
3. Open the printed `https://<pc>.<tailnet>.ts.net` URL on your phone (you can also tap **Add to Home Screen**). `server.py` stays safely bound to `127.0.0.1` and accepts same-host / `X-Forwarded-Host` origins with valid CSRF tokens while rejecting cross-site origins.

## Handoffs and verification

- `Completed` records worker exit, not integration. Automatic and manual review launches require integration evidence, and subsequent reviews must match the current implementation commit and postdate their prerequisites. Reset or failed work invalidates older evidence. A stopped or blocked orchestrator is not proof of a finished release.
- A nonzero exit can coexist with a genuine Git merge. Check the inspector's warning and original dispatch. Missing verification is shown as unknown, not inferred from the merge. For independently rechecked art tickets, the runtime can retain a SHA-256-bound report under `<version>/rechecks/<ticket>.log` and an entry in `reverified-merges.json` keyed by ticket (`run_id`, full merged side `tip`, `result`, `sha256`). The report must identify that exact attempt and commit and contain the focused checks, render checkpoint, and four passing gate results. This does not waive a required review or certify a release.
- Watchdog **degraded** indicates incomplete telemetry or slow polling separately from process liveness. An unknown worktree state is not a clean tree. On WSL the first status poll on a large repository may take several refreshes.

## Tests

```bash
npm test  # Python unittest discovery plus Node frontend tests
```
