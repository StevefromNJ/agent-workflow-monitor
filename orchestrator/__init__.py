"""Project-agnostic deterministic orchestration engine for Agent Workflow Monitor.

Provides:
- common.py: shared repo/git/proc/boundary helpers and profile defaults
- watchdog.py: Upgraded Sub-Agent Watchdog Daemon (v5.1) with pi-profile/pi/agy ACP support
- build_ticket_brief.py: lossless deterministic Ticket Context Packet slicer
- dispatch.py: DAG scheduler, selective-LFS worktree launcher, event-driven wave monitor & deferred verifier
- audit.py: deterministic Section 4 post-run audit & conflict-free branch integration
"""
