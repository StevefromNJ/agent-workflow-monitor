"""Overseer regression tests: isolated runtime, no provider, git, or pipeline calls."""

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


class OverseerTests(unittest.TestCase):
    version = "v0.4.0"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.orch = self.project / "logs"
        self.args = ("demo", self.project, self.orch, self.version)
        self.cfg = mock.Mock(explicit_orch_rel=None)
        self.cfg.get_projects.return_value = [{
            "local_cloned": True, "path": str(self.project), "orch_dir": str(self.orch),
            "id": "demo", "github_slug": "test/demo",
        }]
        self.payload = {"nodes": [], "alerts": []}
        self.enterContext(mock.patch.object(server, "collect_state", return_value=self.payload))
        self.enterContext(mock.patch.dict(os.environ, {
            "WORKFLOW_OVERSEER_CHECK_INTERVAL_SEC": "0", "PI_PROFILE_SWITCH_DIR": tmp.name,
            "WORKFLOW_DEFAULT_MODELS_FILE": str(self.project / "defaults.json"),
        }))
        self.python_process = subprocess.Popen
        self.launch = self.enterContext(mock.patch.object(server.subprocess, "Popen"))
        self.signal = self.enterContext(mock.patch.object(server, "_terminate_pgid_or_pid", return_value=True))
        server.wake_overseer(*self.args)

    def snapshot(self):
        return server.get_overseer_snapshot(*self.args)

    def save(self, **changes):
        state = server._read_overseer_state(self.orch, self.version)
        state.update(changes)
        server._write_overseer_state(self.orch, self.version, state)

    def tick(self, now=None, spawn=False):
        return server.tick_overseer_watchers(self.cfg, now_ts=now, spawn_turns=spawn)

    def finished(self):
        for _ in range(200):
            state = self.snapshot()
            if not state["busy"]:
                return state
            time.sleep(0.01)
        self.fail("worker never released the turn")

    def reply(self, text, rc=0):
        def launch(*args, stdout, **kwargs):
            stdout.write(text + "\n")
            return mock.Mock(pid=123456789, wait=mock.Mock(return_value=rc))
        self.launch.side_effect = launch

    def test_failure_precedence_and_last_success(self):
        for text, rc, expected in [
            ("**Verdict:** `DELEGATED`\n**Observation:** Worker recovered from HTTP 429", 0, "DELEGATED"),
            ("**Verdict:** `HEALTHY`", 1, "FAILED"),
            ("HTTP 503 unavailable\n**Verdict:** `INTERVENED`", 0, "FAILED"),
            ("**Verdict:** `HEALTHY`", -9, "CANCELLED"),
            ("**Verdict:** `HEALTHYISH`", 0, "UNPARSEABLE"),
            ("", 0, "UNPARSEABLE"),
        ]:
            self.reply(text, rc)
            self.assertEqual(server.trigger_overseer_turn(*self.args)[0], 200)
            state = self.finished()
            self.assertEqual(state["last_verdict"], expected)
            self.assertEqual(state["journal"][0]["verdict"], expected)
            self.assertEqual(state["journal"][0]["exit_code"], rc)
            if expected == "DELEGATED":
                success = state["last_turn_utc"]
            else:
                self.assertTrue(state["last_error"])
            self.assertEqual(state["last_success_utc"], success)
            self.assertEqual(state["last_success_verdict"], "DELEGATED")
            self.assertEqual(state["intervention_count"], 1)
            self.assertEqual(state["delegation_count"], 1)

    def test_rate_limit_blocks_automatic_and_manual_checks_without_acknowledging(self):
        self.payload["alerts"] = ["CRASH_DIALOG_DETECTED"]
        self.reply('429: {"message": "overloaded"}\nRetry-After: 300\n**Verdict:** HEALTHY', 1)
        start = time.time()
        self.assertTrue(self.tick(spawn=True))
        state = self.finished()
        self.assertEqual(state["last_verdict"], "FAILED")
        self.assertFalse(state["seen_anomalies"])
        self.assertGreaterEqual(state["retry_after_ts"], start + 300)
        self.assertFalse(self.tick(start + 200, spawn=True))
        self.assertEqual(server.trigger_overseer_turn(*self.args)[0], 429)
        self.launch.assert_called_once()
        self.assertEqual(server._parse_overseer_verdict("HTTP 429\n**Verdict:** HEALTHY")[0], "FAILED")
        self.save(retry_after_ts=0)
        self.reply("**Verdict:** HEALTHY")
        self.assertTrue(self.tick(spawn=True))
        state = self.finished()
        self.assertEqual(state["rate_limit_count"], 0)
        self.assertTrue(state["seen_anomalies"])
        self.assertFalse(self.tick(start + 5000, spawn=True))

    def test_watchdog_window_priority_dedup_resolution_and_new_runs(self):
        alerts = self.payload["alerts"]
        alerts.extend([
            "2026-12-15T01:00:30Z WARN_PROBE_TIMEOUT probe=fs_walk ticket=ARCH-003",
            "2026-12-15T01:00:00Z WARN_PROBE_TIMEOUT probe=fs_walk ticket=ARCH-003",
            "2026-12-15T00:59:59Z CRASH_DIALOG_DETECTED image=CrashReportClientEditor streak=2",
            "2026-12-15T00:59:30Z CRASH_DIALOG_DETECTED image=CrashReportClientEditor streak=1",
            "2026-12-15T00:58:00Z ALERT_PATTERN:GIT_INDEX_LOCK ticket=ORCHESTRATOR log=/tmp/run1.log",
            "WARN_PROBE_TIMEOUT probe=fs_walk ticket=ARCH-004",
            "WARN_PROBE_TIMEOUT probe=fs_walk ticket=ARCH-005 run_id=old",
        ] + ["unrelated"] * 13 + ["PRE_KILL_DIAGNOSTICS ticket=ARCH-006"])
        self.payload["nodes"] = [{"id": "ARCH-005", "runs": [{"run_id": "new"}]}]
        found = self.tick(10)[0]["anomalies"]
        self.assertEqual(len(found), 4)
        self.assertIn("CRASH_DIALOG_DETECTED", found[0]["summary"])
        self.assertEqual(found[0]["severity"], "critical")
        alerts[0] = alerts[0].replace("01:00:30", "01:01:30")
        self.assertFalse(self.tick(100000))
        alerts[4] = alerts[4].replace("run1", "run2")
        self.assertEqual(len(self.tick(100001)[0]["anomalies"]), 1)
        alerts.insert(0, "CRASH_DIALOG_CLEARED")
        self.assertFalse(self.tick(100002))
        self.assertNotIn(found[0]["key"], self.snapshot()["seen_anomalies"])
        alerts.clear()
        self.assertFalse(self.tick(100003))
        self.assertFalse(self.snapshot()["seen_anomalies"])
        alerts.append("CRASH_DIALOG_DETECTED")
        self.assertTrue(self.tick(100004))

    def test_restart_live_pid_blocks_manual_anomaly_periodic_and_reset(self):
        self.save(status="intervening", busy=True, pid=os.getpid(), active_trigger="test",
                  last_turn_utc="2000-01-01T00:00:00Z")
        self.assertTrue(self.snapshot()["busy"])
        self.assertEqual(server.trigger_overseer_turn(*self.args)[0], 409)
        with mock.patch.dict(os.environ, {"WORKFLOW_OVERSEER_CHECK_INTERVAL_SEC": "1"}):
            self.assertFalse(self.tick(spawn=True))
            self.payload["alerts"] = ["CRASH_DIALOG_DETECTED"]
            self.assertFalse(self.tick(spawn=True))
        self.assertEqual(server.reset_overseer_state(self.orch, self.version)[0], 409)
        self.signal.assert_not_called()
        self.launch.assert_not_called()
        self.assertFalse(self.snapshot()["seen_anomalies"])
        with mock.patch.object(server, "pid_alive", return_value=False):
            state = self.snapshot()
        self.assertFalse(state["busy"])
        self.assertEqual(state["status"], "awake")
        self.assertEqual(state["last_verdict"], "FAILED")
        self.assertIsNone(state["journal"][0]["exit_code"])
        self.assertEqual(self.snapshot()["turn_count"], 1)

    @unittest.skipUnless(os.name == "posix", "POSIX file lease")
    def test_restart_during_pid_publication_does_not_truncate_or_duplicate(self):
        path = self.orch / self.version / "overseer" / "current-turn.log"
        self.save(status="intervening", busy=True, pid=None, log_file=str(path))
        with server._overseer_claim_log(path) as fh:
            fh.write("still running\n")
            child = self.python_process(
                [sys.executable, "-B", "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE, stdout=fh,
            )
        # Only the child holds the log lease after a monitor restart.
        with child:
            self.assertTrue(self.snapshot()["busy"])
            self.assertEqual(server.trigger_overseer_turn(*self.args)[0], 409)
            self.assertEqual(path.read_text(), "still running\n")
        self.assertFalse(self.snapshot()["busy"])
        self.launch.assert_not_called()

    def test_cancel_before_pid_publication_and_sleep_do_not_resurrect(self):
        entered, release = threading.Event(), threading.Event()
        def wait_env(*args):
            entered.set()
            release.wait(2)
            return {}
        with mock.patch.object(server, "_overseer_child_env", side_effect=wait_env):
            self.assertEqual(server.trigger_overseer_turn(*self.args)[0], 200)
            self.assertTrue(entered.wait(2))
            try:
                self.assertTrue(self.snapshot()["busy"])
                server.sleep_overseer(self.orch, self.version, reason="manual_sleep")
                self.assertEqual(server.trigger_overseer_turn(*self.args)[0], 409)
            finally:
                release.set()
            state = self.finished()
        self.assertEqual(state["status"], "sleeping")
        self.assertEqual(state["last_verdict"], "CANCELLED")
        self.launch.assert_not_called()
        self.assertEqual(server.reset_overseer_state(self.orch, self.version)[0], 200)
        self.assertFalse((self.orch / self.version / "overseer").exists())

    def test_start_failures_release_busy_and_do_not_acknowledge(self):
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("cannot start")):
            self.assertEqual(server.trigger_overseer_turn(*self.args)[0], 500)
        self.assertEqual(self.snapshot()["last_verdict"], "FAILED")
        self.payload["alerts"] = ["CRASH_DIALOG_DETECTED"]
        self.launch.side_effect = OSError("launch failed")
        self.assertTrue(self.tick(spawn=True))
        state = self.finished()
        self.assertEqual(state["last_verdict"], "FAILED")
        self.assertFalse(state["seen_anomalies"])
        self.assertIn("launch failed", state["last_error"])
        self.assertFalse(self.tick())
        self.payload["alerts"].insert(0, "PRE_KILL_DIAGNOSTICS ticket=ARCH-002")
        self.assertEqual(self.tick()[0]["anomalies"][0]["stage_id"], "ARCH-002")

    def test_restart_pid_reuse_and_verified_stop(self):
        self.save(status="intervening", busy=True, pid=12345, pgid=12345, proc_start_ticks="17")
        with mock.patch.object(server, "pid_alive", return_value=True), \
             mock.patch.object(server, "_overseer_process_start", return_value="18"):
            self.assertFalse(server.stop_overseer_turn(self.orch, self.version)[1]["stopped"])
            self.signal.assert_not_called()
            self.assertFalse(self.snapshot()["busy"])
        self.save(status="intervening", busy=True, pid=12345, pgid=12345, proc_start_ticks="18")
        with mock.patch.object(server, "pid_alive", return_value=True), \
             mock.patch.object(server, "_overseer_process_start", return_value="18"):
            self.assertTrue(server.stop_overseer_turn(self.orch, self.version)[1]["stopped"])
            self.signal.assert_called_once_with(12345, 12345)
            self.assertEqual(server.trigger_overseer_turn(*self.args)[0], 409)
        with mock.patch.object(server, "pid_alive", return_value=False):
            self.assertEqual(self.snapshot()["last_verdict"], "CANCELLED")

    def test_trigger_conflict_not_reported_or_acknowledged(self):
        self.payload["alerts"] = ["CRASH_DIALOG_DETECTED"]
        with mock.patch.object(server, "trigger_overseer_turn", return_value=(409, {})):
            self.assertFalse(self.tick(spawn=True))
        self.assertFalse(self.snapshot()["seen_anomalies"])
