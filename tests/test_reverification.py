import hashlib
from pathlib import Path
import tempfile
import unittest

import server


class ReverificationTests(unittest.TestCase):
    def test_recheck_is_bound_to_attempt_tip_and_complete_gate_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / 'v0.3.0'
            folder = directory / 'rechecks'
            folder.mkdir(parents=True)
            log = folder / 'ARCH-006.log'
            tip = 'a' * 40
            run = {'run_id': 'attempt-3'}
            ticket = 'ARCH-006'
            record = {'result': 'PASS', 'tip': tip, **run}
            def check(expected_tip=tip, attempt=run):
                return server._reverified_merge(directory, {ticket: record}, ticket, attempt, expected_tip)
            def publish(gates):
                text = f'Reverified: {ticket} {tip} attempt-3\nFocused checks: PASS\nRender checkpoint: PASS\nShift-left: PASS\n'
                for name in gates:
                    text += f'## Gate: {name}\n- **Decision:** **PASS**\n'
                log.write_text(text + 'Reverification: PASS\n')
                record['sha256'] = hashlib.sha256(log.read_bytes()).hexdigest()
            self.assertFalse(check())
            gates = ['Code Quality & Design', 'Code Correctness & Maintainability', 'Security & Privacy', 'Art Quality']
            publish(gates[:-1])
            self.assertFalse(check())
            publish(gates)
            self.assertEqual(check(), 'v0.3.0/rechecks/ARCH-006.log')
            self.assertFalse(check('b' * 40))
            self.assertFalse(check(attempt={'run_id': 'attempt-4'}))
            log.write_text('invalid')
            self.assertFalse(check())

    def test_probe_success_retires_old_timeout_without_hiding_current_log_incident(self):
        node = {'id': 'ARCH-001', 'status': 'running', 'live': {
            'run_id': 'ARCH-001-20260101-000000-abc1', 'fs_probe_ok': True,
            'last_fs_probe_success_epoch': server.parse_iso_utc('2026-01-01T00:03:00Z'),
        }}
        lines = ['2026-01-01T00:02:00Z WARN_PROBE_TIMEOUT ticket=ARCH-001 probe=fs_walk',
                 '2026-01-01T00:01:00Z ALERT_PATTERN:GIT_INDEX_LOCK ticket=ARCH-001 log=ARCH-001-20260101-000000.log']
        alerts = server._overseer_watchdog_incidents(lines, [node], 'v0.1.0')
        self.assertEqual(len(alerts), 1)
        self.assertIn('GIT_INDEX_LOCK', alerts[0]['key'])
        node['live']['fs_probe_ok'] = False
        self.assertEqual(len(server._overseer_watchdog_incidents(lines, [node], 'v0.1.0')), 2)

    def test_reconciled_release_wins_over_old_pipeline_status(self):
        state = {'nodes': [{'id': 'RELEASE-LOCK', 'status': 'blocked'}]}
        old = {'stages': {'RELEASE-LOCK': {'status': 'completed'}}}
        self.assertFalse(server._is_release_lock_completed(state, old))
