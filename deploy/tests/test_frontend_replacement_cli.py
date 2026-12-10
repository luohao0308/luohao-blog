from contextlib import closing, nullcontext, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from frontend_host_client import HostClient
from frontend_replacement_cli import main
from test_frontend_replacement import BASELINE


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.state = Path(self.enterContext(TemporaryDirectory()))
        self.host = Mock()
        self.host.observe.return_value = BASELINE

    def command(self, *args, host=None):
        with redirect_stdout(StringIO()) as output:
            status = main(args, host=self.host if host is None else host, state_dir=self.state)
        return status, json.loads(output.getvalue())

    def test_tampered_stored_plan_never_reaches_host(self):
        status, prepared = self.command('preflight')
        self.assertEqual(status, 0)
        with closing(sqlite3.connect(self.state / 'state.sqlite3')) as db, db:
            db.execute("UPDATE frontend_replacement_plans SET payload = '{}'")
        self.host.reset_mock()
        status, output = self.command('execute', '--plan-id', prepared['planId'], '--grant-id', 'test')
        self.assertEqual((status, output), (2, {'status': 'blocked', 'phase': 'plan'}))
        self.assertFalse(self.host.mock_calls)

    def test_socket_unavailable_blocks_preflight(self):
        status, output = self.command('preflight', host=HostClient(self.state / 'missing.sock'))
        self.assertEqual((status, output), (2, {'status': 'blocked', 'phase': 'preflight'}))

    def test_unsafe_state_permissions_block_without_host_access(self):
        self.state.chmod(0o755)
        status, output = self.command('preflight')
        self.assertEqual((status, output), (2, {'status': 'blocked', 'phase': 'state'}))
        self.assertFalse(self.host.mock_calls)

    def test_mutating_socket_call_requires_locked_session(self):
        client = HostClient(self.state / 'missing.sock')
        with self.assertRaisesRegex(RuntimeError, 'operation lock'):
            client.create_candidate(BASELINE, 'a' * 32)


class HostServiceTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timedelta, timezone
        from threading import Thread

        from frontend_host_service import HostService
        from frontend_replacement import Host, Plan, VerifiedApproval

        self.host = Mock(spec=Host)
        self.host.observe.return_value = BASELINE
        self.host.operation.return_value = nullcontext()
        self.plan = Plan(BASELINE)
        self.approval = VerifiedApproval(
            'approved', self.plan.digest, BASELINE.environment, BASELINE.target,
            datetime.now(timezone.utc) + timedelta(minutes=1),
        )
        self.verify = Mock(return_value=self.approval)
        directory = Path(self.enterContext(TemporaryDirectory(dir='/tmp'))).resolve()
        self.socket_path = directory / 'host.sock'
        self.ledger = directory / 'host.sqlite'
        service = self.enterContext(HostService(self.socket_path, self.host, self.verify, self.ledger))
        thread = Thread(target=service.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(service.shutdown)

    def test_host_ledger_rejects_replayed_grant_in_another_session(self):
        for expected in (self.approval, None):
            client = HostClient(self.socket_path)
            with client.operation():
                self.assertEqual(client.verify_approval('approved', self.plan), expected)

    def test_approved_plan_cannot_create_for_a_different_baseline(self):
        from dataclasses import replace

        client = HostClient(self.socket_path)
        with self.assertRaisesRegex(RuntimeError, 'host did not confirm'):
            with client.operation():
                self.assertEqual(client.verify_approval('approved', self.plan), self.approval)
                client.create_candidate(replace(BASELINE, environment='other'), 'a' * 32)
        self.host.create_candidate.assert_not_called()

    def test_record_is_persisted_before_host_create(self):
        from test_frontend_replacement import CANDIDATE

        operation_id = 'b' * 32

        def create(baseline, identity):
            self.assertEqual((baseline, identity), (BASELINE, operation_id))
            with closing(sqlite3.connect(self.ledger)) as db:
                self.assertEqual(
                    db.execute('SELECT operation_id, forward_digest FROM frontend_host_operations').fetchone(),
                    (operation_id, self.plan.digest),
                )
            return CANDIDATE

        self.host.create_candidate.side_effect = create
        client = HostClient(self.socket_path)
        with client.operation():
            self.assertEqual(client.verify_approval('approved', self.plan), self.approval)
            self.assertEqual(client.create_candidate(BASELINE, operation_id), CANDIDATE)


class ApprovalReviewTests(unittest.TestCase):
    def test_plan_and_restore_review_export_exact_digests_without_contacting_host(self):
        from dataclasses import asdict
        from frontend_replacement import Plan, RestorePlan
        from test_frontend_replacement import CANDIDATE
        from frontend_replacement_cli import _save_plan, _state_path

        state = Path(self.enterContext(TemporaryDirectory()))
        ledger = _state_path(state)
        plan = Plan(BASELINE)
        _save_plan(ledger, plan)
        restore = RestorePlan(plan, CANDIDATE, 'b' * 32)
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute('CREATE TABLE frontend_replacement_journal (operation_id TEXT, payload TEXT, outcome TEXT)')
            db.execute('INSERT INTO frontend_replacement_journal VALUES (?, ?, NULL)',
                       (restore.operation_id, json.dumps(asdict(restore))))
        host = Mock()
        for arg, identity, digest in [('--plan-id', plan.digest, plan.digest),
                                      ('--operation-id', restore.operation_id, restore.digest)]:
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(main(['review', arg, identity], host=host, state_dir=state), 0)
            self.assertEqual(json.loads(output.getvalue())['planId'], digest)
        self.assertFalse(host.mock_calls)


class HostProbeEvidenceTests(unittest.TestCase):
    def test_unknown_smoke_keeps_locked_session_for_exit_evidence(self):
        from contextlib import nullcontext
        from threading import Thread
        from frontend_host_service import HostService
        from test_frontend_replacement import CANDIDATE

        host = Mock()
        host.operation.side_effect = nullcontext
        host.smoke.side_effect = RuntimeError('ambiguous proxy response')
        host.confirmed_stopped.return_value = True
        directory = Path(self.enterContext(TemporaryDirectory(dir='/tmp'))).resolve()
        path = directory / 'host.sock'
        service = self.enterContext(HostService(path, host, Mock(), directory / 'host.sqlite'))
        thread = Thread(target=service.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(service.shutdown)
        client = HostClient(path)
        with client.operation():
            self.assertIsNone(client.smoke(CANDIDATE.route_dial, 5))
            self.assertIs(client.confirmed_stopped('registered-route', CANDIDATE), True)
