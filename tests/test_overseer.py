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

    def test_warning_cooldown_supervisor_fs_walk_and_cleared_crash_suppression(self):
        # 1. fs_walk timeouts on ORCHESTRATOR or transient authoring blips (<3 consecutive failures) are suppressed
        self.payload["nodes"] = [
            {"id": "ORCHESTRATOR", "kind": "pipeline", "status": "running", "live": {"run_id": "orch-1", "fs_probe_ok": False, "fs_probe_failures": 5}},
            {"id": "ARCH-001", "kind": "ticket", "status": "running", "live": {"run_id": "arch-1", "fs_probe_ok": False, "fs_probe_failures": 2}},
            {"id": "ARCH-002", "kind": "ticket", "status": "running", "live": {"run_id": "arch-2", "fs_probe_ok": False, "fs_probe_failures": 3}},
        ]
        self.payload["watchdog"] = {"updated_utc": "2026-12-15T10:05:00Z", "crash_dialogs": []}
        self.payload["alerts"] = [
            "2026-12-15T10:04:00Z WARN_PROBE_TIMEOUT probe=fs_walk ticket=ORCHESTRATOR run_id=orch-1",
            "2026-12-15T10:04:00Z WARN_PROBE_TIMEOUT probe=fs_walk ticket=ARCH-001 run_id=arch-1",
            "2026-12-15T10:04:00Z WARN_PROBE_TIMEOUT probe=fs_walk ticket=ARCH-002 run_id=arch-2",
            "2026-12-15T10:04:00Z CRASH_DIALOG_DETECTED image=CrashReportClientEditor streak=2 pids=[123]",
        ]
        evs = self.tick(1000.0)
        self.assertEqual(len(evs), 1)
        self.assertEqual([a["stage_id"] for a in evs[0]["anomalies"]], ["ARCH-002"])

        # 2. When ARCH-002 briefly recovers (evicted from seen_anomalies) and blips again 2 minutes later,
        # warning cooldown prevents re-firing another turn for OVERSEER_WARNING_COOLDOWN_SEC.
        self.payload["alerts"] = []
        self.assertEqual(self.tick(1030.0), [])
        self.assertFalse(self.snapshot()["seen_anomalies"])
        self.payload["alerts"] = ["2026-12-15T10:06:00Z WARN_PROBE_TIMEOUT probe=fs_walk ticket=ARCH-002 run_id=arch-2"]
        self.assertEqual(self.tick(1120.0), [])
        # Once cooldown expires, it can fire again
        self.assertEqual(len(self.tick(1000.0 + server.OVERSEER_WARNING_COOLDOWN_SEC + 10.0)), 1)

    def test_restart_recovers_valid_report_timeout_and_session_rotation(self):
        # 1. Monitor restart with a completed report in current-turn.log recovers HEALTHY instead of FAILED
        odir = server._overseer_dir(self.orch, self.version)
        odir.mkdir(parents=True, exist_ok=True)
        log_p = odir / "current-turn.log"
        log_p.write_text("### Overseer Report\n- **Verdict:** `HEALTHY`\n- **Observation:** Pipeline healthy.\n", encoding="utf-8")
        self.save(status="intervening", busy=True, pid=99999999, active_trigger="manual_check", log_file=str(log_p))
        with mock.patch.object(server, "pid_alive", return_value=False):
            snap = self.snapshot()
        self.assertFalse(snap["busy"])
        self.assertEqual(snap["last_verdict"], "HEALTHY")
        self.assertEqual(snap["last_error"], "")

        # 2. Turn execution timeout terminates process group and records timeout FAILED cleanly
        def hanging_launch(*args, stdout, **kwargs):
            def wait_timeout(timeout=None):
                raise subprocess.TimeoutExpired(cmd="pi", timeout=timeout or 30)
            return mock.Mock(pid=444444, wait=wait_timeout)
        self.launch.side_effect = hanging_launch
        with mock.patch.dict(os.environ, {"WORKFLOW_OVERSEER_TURN_TIMEOUT_SEC": "30"}):
            self.assertEqual(server.trigger_overseer_turn(*self.args)[0], 200)
            snap = self.finished()
        self.assertEqual(snap["last_verdict"], "FAILED")
        self.assertIn("timed out", snap["last_error"].lower())
        self.signal.assert_called_with(444444, 444444)

        # 3. Session rotation triggers when session_turn_count hits OVERSEER_SESSION_MAX_TURNS
        old_sess = odir / "session-old.jsonl"
        old_sess.write_text('{"turn":1}\n', encoding="utf-8")
        self.save(session_file=str(old_sess), session_turn_count=server.OVERSEER_SESSION_MAX_TURNS)
        captured_cmds = []
        def ok_launch(cmd, *args, stdout, **kwargs):
            captured_cmds.append(cmd)
            stdout.write("**Verdict:** `HEALTHY`\n**Observation:** Rotated ok.\n")
            return mock.Mock(pid=123456789, wait=mock.Mock(return_value=0))
        self.launch.side_effect = ok_launch
        self.assertEqual(server.trigger_overseer_turn(*self.args)[0], 200)
        snap = self.finished()
        self.assertNotEqual(snap["session_file"], str(old_sess))
        self.assertEqual(snap["session_turn_count"], 1)
        self.assertIn("recent_journal_recap", captured_cmds[-1][-1])

        # 4. Oversized prompt offloads full context to current-context.json instead of exceeding argv bounds
        huge_nodes = [{"id": f"ARCH-{i:03d}", "kind": "ticket", "status": "merged", "exit_reason": "x" * 200} for i in range(250)]
        prompt = server._build_overseer_turn_prompt(
            "demo", self.project, self.orch, self.version, "manual_check", [],
            {"nodes": huge_nodes, "alerts": ["A" * 50000]}, {}, snap,
            {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"},
        )
        self.assertLess(len(prompt.encode("utf-8")), 10000)
        self.assertIn("current-context.json", prompt)
        self.assertTrue((odir / "current-context.json").is_file())

    def test_dead_pid_clean_exit_pre_exec_watchdog_and_impl_pr_merge_gate(self):
        active_dir = self.orch / "active"
        active_dir.mkdir(parents=True, exist_ok=True)
        (active_dir / "ARCH-009.exit.json").write_text('{"run_id": "r9", "exit_code": 0}', encoding="utf-8")
        payload = {
            "nodes": [
                {"id": "PRODUCT-MANAGER", "kind": "pipeline", "status": "running", "runs": []},
                {"id": "ORCHESTRATOR", "kind": "pipeline", "status": "running", "runs": []},
                {"id": "ARCH-009", "kind": "ticket", "status": "running", "live": {"pid": 99999998, "run_id": "r9"}, "runs": []},
                {"id": "REM1-IMP-FAIL", "kind": "ticket", "status": "failed", "runs": [{"run_id": "rf1", "exit_code": -15}]},
            ],
            "watchdog_health": {"healthy": False, "state": "OFFLINE", "reason": "offline"},
            "alerts": [],
        }
        with mock.patch.object(server, "pid_alive", return_value=False):
            # Immediately: dead_pid suppressed by clean .exit.json; stage_failed in grace window while ORCHESTRATOR runs;
            # watchdog_unhealthy fires because ORCHESTRATOR/ARCH-009 are running (and uses state="OFFLINE").
            anoms_t0 = server.detect_overseer_anomalies(self.project, self.orch, self.version, payload, {}, now_ts=100.0)
            kinds_t0 = {a["kind"] for a in anoms_t0}
            self.assertNotIn("dead_pid", kinds_t0)
            self.assertNotIn("stage_failed", kinds_t0)
            self.assertIn("watchdog_unhealthy", kinds_t0)
            wd_anom = next(a for a in anoms_t0 if a["kind"] == "watchdog_unhealthy")
            self.assertEqual(wd_anom["key"], "watchdog_unhealthy:OFFLINE")

            # After grace window expires while REM1-IMP-FAIL stays failed, stage_failed fires
            anoms_t1 = server.detect_overseer_anomalies(
                self.project, self.orch, self.version, payload, {}, now_ts=100.0 + server.OVERSEER_ORCH_RETRY_GRACE_SEC + 1.0
            )
            self.assertIn("stage_failed", {a["kind"] for a in anoms_t1})

        # Pre-exec PM alone must NOT trigger watchdog_unhealthy
        pm_only = {
            "nodes": [{"id": "PRODUCT-MANAGER", "kind": "pipeline", "status": "running", "runs": []}],
            "watchdog_health": {"healthy": False, "state": "OFFLINE", "reason": "offline"},
            "alerts": [],
        }
        self.assertEqual(server.detect_overseer_anomalies(self.project, self.orch, self.version, pm_only, {}, now_ts=200.0), [])

        # _check_pr_merged_status must NOT treat a merged -spec PR as merged while -impl PR is still OPEN
        def fake_gh(cmd, **kwargs):
            if "view" in cmd:
                return '{"state": "MERGED", "mergedAt": "2026-12-14T12:00:00Z", "number": 10, "headRefName": "v0.4.0-spec"}'
            if "--state" in cmd and "open" in cmd:
                return '[{"number": 11, "headRefName": "v0.4.0-impl"}]'
            return '[{"number": 10, "headRefName": "v0.4.0-spec", "mergedAt": "2026-12-14T12:00:00Z"}]'

        with mock.patch.object(server.shutil, "which", return_value="gh"), \
             mock.patch.object(server, "run_cmd", side_effect=fake_gh):
            res = server._check_pr_merged_status(self.project, self.version, pr_number=10, github_slug="test/demo", force_refresh=True)
        self.assertTrue(res["checked"])
        self.assertFalse(res["merged"])
        self.assertEqual(res["state"], "OPEN")

    def test_overseer_cache_safe_command_compact_delta_prompt_and_win_probe_suppression(self):
        # 1. Default Overseer config uses low thinking & event-driven zero-token periodic check
        self.assertEqual(server.FALLBACK_ROLE_DEFAULTS["overseer"]["thinking"], "low")
        self.assertEqual(server.OVERSEER_PERIODIC_CHECK_SEC, 0.0)

        # 2. _overseer_command emits identical --append-system-prompt + --no-skills + --no-context-files on Turn 1 AND Turn 2+
        odir = server._overseer_dir(self.orch, self.version)
        odir.mkdir(parents=True, exist_ok=True)
        sess = odir / "session-test.jsonl"
        ov_cfg = {"provider": "opencode-go", "model": "deepseek-v4.1-flash", "thinking": "low"}
        rem_cfg = {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"}
        st = server._read_overseer_state(self.orch, self.version)
        cmd1 = server._overseer_command("demo", self.project, self.orch, self.version, "manual_check", [], {}, {}, st, ov_cfg, rem_cfg, sess, True)
        cmd2 = server._overseer_command("demo", self.project, self.orch, self.version, "manual_check", [], {}, {}, st, ov_cfg, rem_cfg, sess, False)
        for cmd in (cmd1, cmd2):
            self.assertIn("--no-skills", cmd)
            self.assertIn("--no-context-files", cmd)
            self.assertIn("--append-system-prompt", cmd)
        self.assertEqual(
            cmd1[cmd1.index("--append-system-prompt") + 1],
            cmd2[cmd2.index("--append-system-prompt") + 1],
        )

        # 3. Delta prompt collapses clean merged/completed stages into ID lists while preserving active stages
        state_payload = {
            "nodes": [
                {"id": "ARCH-001", "kind": "ticket", "status": "merged", "role_key": "implementer"},
                {"id": "ARCH-002", "kind": "ticket", "status": "completed", "role_key": "designer"},
                {"id": "ARCH-003", "kind": "ticket", "status": "running", "role_key": "implementer", "live": {"idle_sec": 12, "elapsed_sec": 300}},
            ],
            "alerts": [],
        }
        prompt = server._build_overseer_turn_prompt(
            "demo", self.project, self.orch, self.version, "manual_check", [],
            state_payload, {}, st, rem_cfg,
        )
        self.assertIn('"completed_stages"', prompt)
        self.assertIn('"ARCH-001"', prompt)
        self.assertIn('"active_or_pending_stages"', prompt)
        self.assertIn("AT MOST 1 batched bash command", prompt)

        # 4. Recovered WARN_PROBE_TIMEOUT probe=win_probe is suppressed when win_probe_ok=True postdates alert
        incidents = server._overseer_watchdog_incidents(
            ["2026-12-15T10:00:00Z WARN_PROBE_TIMEOUT probe=win_probe ticket=WATCHDOG"],
            [],
            self.version,
            watchdog_status={"updated_utc": "2026-12-15T10:01:00Z", "win_probe_ok": True},
        )
        self.assertEqual(incidents, [])
