#!/usr/bin/env python3
"""Unit tests for the project-agnostic Agent Workflow Monitor server."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import server  # noqa: E402


class TestProjectDiscoveryAndParsing(unittest.TestCase):
    def test_discover_multiple_projects_and_custom_orch_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo_a = base / "alpha-app"
            repo_b = base / "beta-game"
            ignored = base / "not-a-repo"
            for r in (repo_a, repo_b):
                r.mkdir()
                subprocess.run(["git", "-C", str(r), "init", "-q"], check=True)
            ignored.mkdir()

            # alpha-app uses .orchestrator
            (repo_a / ".orchestrator" / "v1.0.0").mkdir(parents=True)
            # beta-game uses Saved/Logs/orchestrator
            (repo_b / "Saved" / "Logs" / "orchestrator" / "v0.2.0").mkdir(parents=True)

            projects = server.discover_projects([], [base])
            ids = {p["id"] for p in projects}
            self.assertEqual(ids, {"alpha-app", "beta-game"})
            by_id = {p["id"]: p for p in projects}
            self.assertTrue(by_id["alpha-app"]["orch_dir"].endswith(".orchestrator"))
            self.assertTrue(by_id["beta-game"]["orch_dir"].endswith("Saved/Logs/orchestrator"))

    def test_generic_ticket_spec_parsing(self) -> None:
        spec_text = """
## Implementation Tickets

| ID | Title | Owner | Scope | Depends On | ACs | Checks |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| TASK-001 | Core API | Implementer | Build REST API | None | AC-01, AC-02 | TEST-01 |
| TASK-002 | UI Client | Designer | Build dashboard | TASK-001 | AC-03 | QA-01 |

### Execution Plan

| Group | Tickets | Parallel | Notes |
| :--- | :--- | :--- | :--- |
| Group 1 | TASK-001 | No | Foundation |
| Group 2 | TASK-002 | Yes | Frontend |
"""
        tickets, groups = server.parse_tech_spec(spec_text)
        self.assertEqual([t["id"] for t in tickets], ["TASK-001", "TASK-002"])
        self.assertEqual(tickets[1]["depends_on"], ["TASK-001"])
        self.assertEqual(tickets[0]["checks"], ["TEST-01"])
        self.assertEqual(len(groups), 2)
        self.assertTrue(groups[1]["parallel"])

    def test_log_metadata_supports_provider_model_and_exit_footer(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            orch = Path(td)
            log_p = orch / "v1.0.0" / "TASK-002-20261212-120000.log"
            log_p.parent.mkdir(parents=True)
            log_p.write_text(
                "\n".join(
                    [
                        "=== ORCHESTRATOR CHILD DISPATCH ===",
                        "Ticket ID:    TASK-002",
                        "Run ID:       TASK-002-20261212-120000-ab12",
                        "Role Profile: agents/designer.md (designer)",
                        "Runtime:      pi-profile (provider=openai-codex, model=gpt-6.3-astra, thinking=high)",
                        "Worktree:     /tmp/wt-task-002",
                        "Branch:       v1.0.0-impl-TASK-002",
                        "Base SHA:     deadbeef",
                        "Dispatch UTC: 2026-12-12T12:00:00Z",
                        "===================================",
                        "done",
                        "=== ORCHESTRATOR CHILD EXIT code=0 utc=2026-12-12T12:03:20Z ===",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            meta = server.parse_log_metadata(log_p, orch)
            self.assertEqual(meta["ticket_id"], "TASK-002")
            self.assertEqual(meta["role"], "designer")
            self.assertEqual(meta["provider"], "openai-codex")
            self.assertEqual(meta["model"], "gpt-6.3-astra")
            self.assertEqual(meta["thinking"], "high")
            self.assertEqual(meta["exit_code"], 0)
            self.assertEqual(meta["duration_sec"], 200)

    def test_tick_log_regex_v50_and_v51(self) -> None:
        v50 = "[2026-12-13T00:19:21Z] TICK seq=100 active=1 win=2 tick_ms=1553"
        v51 = "2026-12-13T00:25:00Z TICK seq=101 active=2 win_workers=3 crash=1 tick_ms=420 win_probe_ok=True"
        m50 = server.TICK_LOG_RE.match(v50)
        m51 = server.TICK_LOG_RE.match(v51)
        self.assertIsNotNone(m50)
        self.assertIsNotNone(m51)
        assert m50 and m51
        self.assertEqual(int(m50.group(4)), 2)
        self.assertEqual(int(m50.group(6)), 1553)
        self.assertEqual(int(m51.group(4)), 3)
        self.assertEqual(int(m51.group(5)), 1)
        self.assertEqual(int(m51.group(6)), 420)

    def test_collect_state_on_generic_repo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "demo-service"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            (repo / "docs" / "specs").mkdir(parents=True)
            (repo / "docs" / "specs" / "v1.0.0-technical-spec.md").write_text(
                """
## Implementation Tickets

| ID | Title | Owner | Scope | Depends On | ACs | Checks |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| ENG-001 | Setup DB | Implementer | Add migrations | None | AC-01 | TEST-01 |

### Execution Plan

| Group | Tickets | Parallel | Notes |
| :--- | :--- | :--- | :--- |
| Group 1 | ENG-001 | No | Initial |
""",
                encoding="utf-8",
            )
            orch = repo / ".orchestrator" / "v1.0.0"
            orch.mkdir(parents=True)
            (repo / ".orchestrator" / "status.json").write_text(
                json.dumps({"state": "STOPPED", "version": "5.1.0", "heartbeat_seq": 4}),
                encoding="utf-8",
            )
            projects = server.discover_projects([repo], [])
            state = server.collect_state(repo, projects[0]["id"], projects)
            self.assertEqual(state["project"]["name"], "demo-service")
            self.assertEqual(state["project"]["version"], "v1.0.0")
            self.assertEqual(state["summary"]["total"], 1)
            self.assertEqual(state["summary"]["ready"], 1)
            self.assertEqual(state["nodes"][0]["id"], "ENG-001")
            # No quality-gates or agents/*.md in this minimal repo -> no forced art/code review stages
            self.assertEqual(len(state["nodes"]), 1)


if __name__ == "__main__":
    unittest.main()
