"""Dashboard tests with synthetic checkout metadata; no external processes or network."""

import json
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import server


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for patch in (mock.patch.object(server, "_CACHE", {}),
                      mock.patch.object(server, "_PR_CACHE", {}),
                      mock.patch.object(server.subprocess, "run", side_effect=AssertionError("unexpected command"))):
            patch.start()
            self.addCleanup(patch.stop)

    def test_isolated_checkout_runtime_id_and_registry(self):
        a, b = self.root / "a", self.root / "b"
        for path in (a, b):
            (path / "runtime").mkdir(parents=True)
        with mock.patch.object(server, "_command_output", return_value=""), mock.patch.object(
            server, "fetch_github_spec_prs", return_value={"github_versions": ["v1.0.0"]}
        ) as fetch:
            def load(path, project="same", runtime="runtime", projects=None):
                return server.collect_state(path, project, projects or [], "v1.0.0", runtime, "org/repo")

            first = load(a, projects=[{"id": "one"}])
            self.assertEqual(load(a, runtime=str(a / "runtime"))["projects"], [])
            self.assertEqual(first["projects"], [{"id": "one"}])
            self.assertEqual(load(b)["project"]["path"], str(b))
            self.assertEqual(load(a, project="other")["project"]["id"], "other")
            self.assertEqual(load(a, runtime="other")["project"]["orch_dir"], str(a / "other"))
            self.assertEqual(fetch.call_count, 4)

    def test_checkout_specific_github_pr_spec(self):
        raw = json.dumps([{"headRefName": "v1.0.0-spec", "headRefOid": "aaaa", "number": 1}])
        def command(cmd, **kwargs):
            if "list" in cmd:
                return raw
            return "product spec" if "show" in cmd and cmd[2] == str(self.root / "a") else ""

        with mock.patch.object(server.shutil, "which", return_value="gh"), mock.patch.object(server, "run_cmd", side_effect=command):
            for name, present in (("a", True), ("b", False)):
                checkout = self.root / name
                (checkout / ".git").mkdir(parents=True)
                result = server.fetch_github_spec_prs(checkout, None, github_slug="org/shared")
                self.assertEqual(result["prs"][0]["has_product_spec"], present)

    def test_dashboard_rejects_ambiguous_or_missing_checkout(self):
        handler = object.__new__(server.WorkflowHandler)
        handler.config = server.MonitorConfig([], [])
        handler.config.get_projects = lambda: [{"id": p, "github_slug": "org/shared"} for p in ("a", "b")]
        handler.send_json = mock.Mock()
        for route, name, code in (("state", "org/shared", 409), ("activity", "missing", 404)):
            handler.path = f"/api/{route}?project={name}"
            handler.do_GET()
            self.assertEqual(handler.send_json.call_args.kwargs["status"], code)

    def test_slow_state_coalesces_and_ttl_begins_at_completion(self):
        started, release, joined = threading.Event(), threading.Event(), threading.Event()
        clock = mock.Mock(wraps=time)
        clock.monotonic.return_value = 1.0
        def collect(*args, **kwargs):
            started.set()
            self.assertTrue(release.wait(2))
            clock.monotonic.return_value = 20.0
            return {"sample": 42}

        original = server._snapshot_future
        def observe(*args, **kwargs):
            result = original(*args, **kwargs)
            if not result.done():
                joined.set()
            return result

        with mock.patch.object(server, "time", clock), mock.patch.object(server, "_snapshot_future", observe), \
             mock.patch.object(server, "_collect_state_snapshot", side_effect=collect) as build, ThreadPoolExecutor(2) as pool:
            one = pool.submit(server.collect_state, self.root, "a", [])
            self.assertTrue(started.wait(2))
            two = pool.submit(server.collect_state, self.root, "a", [{"id": "two"}])
            try:
                self.assertTrue(joined.wait(2))
            finally:
                release.set()
            self.assertEqual(one.result()["projects"], [])
            self.assertEqual(two.result()["projects"], [{"id": "two"}])
            self.assertEqual(server.collect_state(self.root, "a", [])["sample"], 42)
            self.assertEqual(build.call_count, 1)
            clock.monotonic.return_value += server.CACHE_TTL_SEC + 1
            server.collect_state(self.root, "a", [])
            self.assertEqual(build.call_count, 2)

    def test_failure_and_reset_do_not_poison_cache(self):
        def replaced(*args, **kwargs):
            with server._CACHE_LOCK:
                server._CACHE.clear()
            return {"old": True}
        with mock.patch.object(server, "_collect_state_snapshot", side_effect=RuntimeError("failed")):
            with self.assertRaises(RuntimeError):
                server.collect_state(self.root, "a", [])
        with mock.patch.object(server, "_collect_state_snapshot", side_effect=replaced):
            server.collect_state(self.root, "a", [])
        with mock.patch.object(server, "_collect_state_snapshot", return_value={"old": False}):
            self.assertFalse(server.collect_state(self.root, "a", [])["old"])

    def test_command_exit_timeout_and_successful_empty_status_are_distinct(self):
        for result, expected in ((subprocess.TimeoutExpired("status", 3), None), (OSError(), None),
                                 ((1, ""), None), ((0, "bad"), None), ((0, ""), 0), ((0, " M dirty.txt\n"), 1)):
            def command(cmd, **kwargs):
                if "status" not in cmd:
                    return subprocess.CompletedProcess(cmd, 1, stdout="partial")
                if isinstance(result, Exception):
                    raise result
                return subprocess.CompletedProcess(cmd, result[0], stdout=result[1])
            with self.subTest(result=result), mock.patch.object(server.subprocess, "run", side_effect=command):
                info = server.get_worktree_git_info(self.root, self.root, "branch", "base")
                self.assertEqual(info["dirty_count"], expected)
                self.assertEqual(info["dirty_known"], expected is not None)
                self.assertFalse(info["history_known"])
                self.assertIsNone(info["ahead_count"])

    def _ticket_fixture(self, exit_code=1):
        repo = self.root
        (repo / ".git").mkdir(exist_ok=True)
        spec = repo / "docs/specs/v1.0.0-technical-spec.md"
        spec.parent.mkdir(parents=True, exist_ok=True)
        spec.write_text("## Implementation Tickets\n"
                        "| ID | Title | Owner | Scope | Depends On | ACs | Checks |\n"
                        "| --- | --- | --- | --- | --- | --- | --- |\n"
                        "| ARCH-001 | Test | Implementer | a | None | AC-01 | QA-01 |\n")
        log = repo / ".orchestrator/v1.0.0/ARCH-001-20260101-000000.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("=== ORCHESTRATOR CHILD DISPATCH ===\nTicket ID: ARCH-001\n"
                       "Run ID: ARCH-001-20260101-000000-aaaa\nBranch: v1.0.0-impl-ARCH-001\n"
                       f"Base SHA: {'1'*40}\nDispatch UTC: 2026-01-01T00:00:00Z\n"
                       f"=== ORCHESTRATOR CHILD EXIT code={exit_code} utc=2026-01-01T00:10:00Z ===\n")
        self.outputs = {
            "worktree": f"worktree {repo}\nHEAD aaaaaaaa\nbranch refs/heads/v1.0.0-impl-ARCH-001\n",
            "for-each-ref": "refs/heads/v1.0.0-impl\tbbbbbbbb\nrefs/heads/v1.0.0-impl-ARCH-001\taaaaaaaa\n",
            "--merged": "v1.0.0-impl-ARCH-001\n",
            "--merges": "abcdef12|cccccccc aaaaaaaa|1800000000|Merge v1.0.0-impl-ARCH-001 into v1.0.0-impl\n",
            "log": "aaaaaaaa|Done|2026-01-01\n", "rev-list": "1\n", "status": "",
            "merge-base": "1" * 40,
        }

    def _command(self, cmd, *args, **kwargs):
        return next((out for arg, out in self.outputs.items() if arg in cmd), "")

    def _ticket(self):
        state = server.collect_state(self.root, "project", [], "v1.0.0")
        return next(n for n in state["nodes"] if n["id"] == "ARCH-001")

    def test_merge_requires_known_git_evidence_for_both_exit_paths(self):
        with mock.patch.object(server, "_command_output", side_effect=self._command):
            for exit_code in (0, 1):
                self._ticket_fixture(exit_code)
                server._CACHE.clear()
                self.assertEqual(self._ticket()["status"], "merged")
                for arg in self.outputs:
                    with self.subTest(exit_code=exit_code, command=arg), mock.patch.dict(self.outputs, {arg: None}):
                        server._CACHE.clear()
                        node = self._ticket()
                        self.assertNotEqual(node["status"], "merged")
                        self.assertFalse(node["merged_with_warning"])
                        self.assertIsNone(node["merge_commit"])
                        if exit_code == 0:
                            merge_step = next(s for s in node["substeps"] if s["id"] == "merge")
                            self.assertEqual(merge_step["detail"], "Git status unknown")
                self.outputs["worktree"] = f"worktree {self.root}\nHEAD bbbbbbbb\nbranch refs/heads/v1.0.0-impl\n"
                server._CACHE.clear()
                self.assertEqual(self._ticket()["status"], "merged")  # Branch only, no tree to check.
                self.outputs["for-each-ref"] = "refs/heads/v1.0.0-impl\tbbbbbbbb\n"
                self.outputs["--merged"] = "v1.0.0-impl\n"
                self.outputs["show"] = "1800000000|Done"
                server._CACHE.clear()
                self.assertEqual(self._ticket()["status"], "merged")  # Confirmed deleted branch.

    def test_exit_does_not_inherit_clean_status_from_prior_attempt(self):
        with mock.patch.object(server, "_command_output", side_effect=self._command), mock.patch.object(server, "CACHE_TTL_SEC", 0):
            self._ticket_fixture(exit_code=0)
            self.assertEqual(self._ticket()["status"], "merged")
            self._ticket_fixture(exit_code=1)
            self.outputs["status"] = None
            node = self._ticket()
            self.assertEqual(node["status"], "failed")
            self.assertIsNone(node["git"]["dirty_count"])

    def test_slow_status_is_bounded_and_shared_across_snapshots(self):
        self._ticket_fixture()
        started, release = threading.Event(), threading.Event()
        def slow_status(root):
            started.set()
            release.wait(3)
            return 1, [{"status": "M", "path": "file"}]
        with mock.patch.object(server, "_command_output", side_effect=self._command) as commands, \
             mock.patch.object(server, "_read_git_status", side_effect=slow_status) as poll, \
             mock.patch.object(server, "CACHE_TTL_SEC", 0):
            try:
                before = time.monotonic()
                for _ in range(2):
                    node = self._ticket()
                    self.assertIsNone(node["git"]["dirty_count"])
                    self.assertNotEqual(node["status"], "merged")
                self.assertTrue(started.is_set())
                self.assertLess(time.monotonic() - before, 1)
            finally:
                release.set()
            next(f for key, (_, f) in server._CACHE.items() if key[0] == "status").result(2)
            self.assertEqual(self._ticket()["git"]["dirty_count"], 1)
            self.assertEqual(poll.call_count, 1)
            self.assertEqual(sum("rev-list" in c.args[0] for c in commands.call_args_list), 1)
