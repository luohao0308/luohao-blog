from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import frontend_replacement as replacement


BASELINE = replacement.Baseline(
    'staging', 'frontend', 'original', 'sha256:' + 'a' * 64,
    'caddy:frontend', 'original:3000', 'b' * 64, 'c' * 64,
)
CANDIDATE = replacement.Candidate(
    'candidate', BASELINE.image_id, 'candidate:3000', BASELINE.configuration_sha256,
)
ORIGINAL = replacement.Candidate(
    BASELINE.original_id, BASELINE.image_id, BASELINE.route_dial, BASELINE.configuration_sha256,
)


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.journal = Path(directory.name) / 'journal.sqlite'
        self.host = self.make_host()
        self.approve = Mock(return_value=True)

    def make_host(self, dial=BASELINE.route_dial):
        host = Mock(spec=replacement.Host)
        host.observe.return_value = BASELINE
        host.operation.return_value = nullcontext()
        host.unrelated_fingerprint.return_value = BASELINE.unrelated_sha256
        host.create_candidate.return_value = CANDIDATE
        host.find_candidate.return_value = CANDIDATE
        host.settle.return_value = True
        host.healthy.return_value = True
        host.confirmed_stopped.return_value = False
        host.current_route.return_value = dial
        host.smoke.return_value = True

        def switch_route(route, expected, destination, operation_id):
            self.assertEqual(route, BASELINE.route_id)
            self.assertEqual(expected, host.current_route.return_value)
            self.assertTrue(operation_id)
            host.current_route.return_value = destination.route_dial
            return True

        host.replace_route.side_effect = switch_route
        return host

    def execute(self, plan=None, **kwargs):
        if plan is None:
            plan = replacement.prepare(self.host)
        return replacement.execute(self.host, plan, self.approve, journal=self.journal, **kwargs)

    def test_preflight_reads_only_the_baseline(self):
        plan = replacement.prepare(self.host)
        self.assertEqual(plan.baseline, BASELINE)
        self.assertEqual(len(plan.digest), 64)
        self.assertNotEqual(plan.digest, replace(plan, health_timeout=29).digest)
        self.assertNotEqual(plan.digest, replace(plan, baseline=replace(BASELINE, environment='other')).digest)
        self.assertEqual(len(self.host.mock_calls), 1)

    def test_incomplete_or_wrong_target_rejected(self):
        for baseline in (None, replace(BASELINE, target='backend'), replace(BASELINE, image_id='frontend:latest')):
            with self.subTest(baseline=baseline):
                self.host.observe.return_value = baseline
                with self.assertRaisesRegex(replacement.ReplacementError, '^preflight:'):
                    replacement.prepare(self.host)

    def test_environment_or_image_drift_does_not_consume_approval(self):
        plan = replacement.prepare(self.host)
        for changed in (replace(BASELINE, environment='other'), replace(BASELINE, image_id='sha256:' + 'd' * 64)):
            with self.subTest(changed=changed):
                self.host.observe.return_value = changed
                with self.assertRaisesRegex(replacement.ReplacementError, '^preflight:'):
                    self.execute(plan)
        self.approve.assert_not_called()
        self.host.create_candidate.assert_not_called()

    def test_failed_approval_keeps_host_read_only(self):
        plan = replacement.prepare(self.host)
        self.approve.return_value = False
        with self.assertRaisesRegex(replacement.ReplacementError, '^approval:'):
            self.execute(plan)
        self.approve.assert_called_once_with(plan)
        self.host.create_candidate.assert_not_called()
        self.host.replace_route.assert_not_called()

    def test_verified_approval_is_exact_and_consumed_once(self):
        plan = replacement.prepare(self.host)
        approval = replacement.VerifiedApproval(
            'approval-1', plan.digest, BASELINE.environment, BASELINE.target,
            datetime.now(timezone.utc) + timedelta(minutes=1),
        )
        with TemporaryDirectory() as directory:
            ledger = Path(directory) / 'approvals.sqlite'
            def consume(ticket):
                return replacement.consume_verified_approval(ledger, ticket, plan)

            for ticket in (
                replace(approval, plan_digest='d' * 64),
                replace(approval, environment='production'),
                replace(approval, target='backend'),
                replace(approval, expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)),
            ):
                self.assertFalse(consume(ticket))
            self.assertFalse(ledger.exists())
            with ThreadPoolExecutor(max_workers=2) as workers:
                self.assertEqual(sorted(workers.map(consume, [approval, approval])), [False, True])
            self.assertFalse(consume(approval))

    def test_candidate_configuration_drift_prevents_switch(self):
        self.host.create_candidate.return_value = replace(CANDIDATE, configuration_sha256='d' * 64)
        with self.assertRaisesRegex(replacement.ReplacementError, '^create:'):
            self.execute()
        self.host.replace_route.assert_not_called()

    def test_unhealthy_candidate_before_switch_remains_pending_until_reconciled(self):
        plan = replacement.prepare(self.host)
        self.host.healthy.return_value = False
        with self.assertRaisesRegex(replacement.ReplacementError, '^candidate-health:') as failed:
            self.execute(plan)
        operation_id = failed.exception.operation_id
        self.assertTrue(operation_id)
        self.host.create_candidate.assert_called_once_with(BASELINE, operation_id)
        self.host.replace_route.assert_not_called()
        with self.assertRaisesRegex(replacement.ReplacementError, '^journal:') as blocked:
            self.execute(plan)
        self.assertEqual(blocked.exception.operation_id, operation_id)
        self.approve.assert_called_once_with(plan)

        fresh_host = self.make_host()
        approval = Mock(return_value=True)
        result = replacement.restore(fresh_host, operation_id, approval, journal=self.journal)
        self.assertEqual(result.status, 'original-verified')
        self.assertEqual(result.operation_id, operation_id)
        fresh_host.healthy.assert_called_once_with(ORIGINAL, plan.health_timeout)
        fresh_host.replace_route.assert_not_called()
        approval.assert_not_called()

    def test_switch_compare_and_set_conflict_stops_at_switch(self):
        self.host.replace_route.side_effect = None
        self.host.replace_route.return_value = False
        with self.assertRaisesRegex(replacement.ReplacementError, '^switch:'):
            self.execute()
        self.host.replace_route.assert_called_once()
        self.host.smoke.assert_not_called()

    def test_unknown_smoke_result_stops_without_rollback(self):
        self.host.smoke.side_effect = TimeoutError()
        with self.assertRaisesRegex(replacement.ReplacementError, '^smoke:') as failed:
            self.execute()
        self.host.replace_route.assert_called_once_with(
            BASELINE.route_id, BASELINE.route_dial, CANDIDATE, failed.exception.operation_id,
        )
        self.approve.assert_called_once()

    def test_original_unhealthy_after_cutover_prevents_rollback(self):
        self.host.smoke.return_value = False
        self.host.healthy.side_effect = [True, False]
        with self.assertRaisesRegex(replacement.ReplacementError, '^restore:'):
            self.execute()
        self.host.replace_route.assert_called_once()

    def test_confirmed_failure_needs_separate_restore_approval(self):
        plan = replacement.prepare(self.host)
        self.host.smoke.return_value = False
        approve_restore = Mock(return_value=False)
        with self.assertRaisesRegex(replacement.ReplacementError, '^restore-approval:') as refused:
            self.execute(plan, consume_restore_approval=approve_restore)
        restore = replacement.RestorePlan(plan, CANDIDATE, refused.exception.operation_id)
        self.assertNotEqual(restore.digest, plan.digest)
        approve_restore.assert_called_once_with(restore)
        self.host.replace_route.assert_called_once()

    def test_replacement_journal_blocks_another_execution_before_switch_returns(self):
        plan = replacement.prepare(self.host)
        next_host = self.make_host()
        next_approval = Mock(return_value=True)
        switch_route = self.host.replace_route.side_effect

        def check_journal_then_switch(route, expected, destination, operation_id):
            with self.assertRaisesRegex(replacement.ReplacementError, '^journal:') as blocked:
                replacement.execute(next_host, plan, next_approval, journal=self.journal)
            self.assertEqual(blocked.exception.operation_id, operation_id)
            next_approval.assert_not_called()
            next_host.create_candidate.assert_not_called()
            return switch_route(route, expected, destination, operation_id)

        self.host.replace_route.side_effect = check_journal_then_switch
        result = self.execute(plan)
        self.assertEqual(result.status, 'switched')
        self.host.replace_route.assert_called_once_with(
            BASELINE.route_id, BASELINE.route_dial, CANDIDATE, result.operation_id,
        )

    def test_lost_candidate_creation_response_leaves_durable_operation_for_reconciliation(self):
        plan = replacement.prepare(self.host)
        next_host = self.make_host()
        next_approval = Mock(return_value=True)

        def verify_pending_then_lose_response(baseline, operation_id):
            self.assertEqual(baseline, BASELINE)
            self.assertTrue(operation_id)
            with self.assertRaisesRegex(replacement.ReplacementError, '^journal:') as blocked:
                replacement.execute(next_host, plan, next_approval, journal=self.journal)
            self.assertEqual(blocked.exception.operation_id, operation_id)
            raise TimeoutError()

        self.host.create_candidate.side_effect = verify_pending_then_lose_response
        with self.assertRaisesRegex(replacement.ReplacementError, '^create:') as lost:
            self.execute(plan)
        operation_id = lost.exception.operation_id
        self.host.create_candidate.assert_called_once_with(BASELINE, operation_id)
        self.host.replace_route.assert_not_called()
        with self.assertRaisesRegex(replacement.ReplacementError, '^journal:') as blocked:
            replacement.execute(next_host, plan, next_approval, journal=self.journal)
        self.assertEqual(blocked.exception.operation_id, operation_id)
        next_host.create_candidate.assert_not_called()
        next_approval.assert_not_called()

        next_host.settle.return_value = False
        with self.assertRaisesRegex(replacement.ReplacementError, '^settle:') as unsettled:
            replacement.restore(next_host, operation_id, next_approval, journal=self.journal)
        self.assertEqual(unsettled.exception.operation_id, operation_id)
        next_host.settle.assert_called_once_with(operation_id)
        next_host.find_candidate.assert_not_called()

        next_host.settle.return_value = True
        result = replacement.restore(next_host, operation_id, next_approval, journal=self.journal)
        self.assertEqual(result.status, 'original-verified')
        self.assertEqual(result.candidate, CANDIDATE)
        self.assertEqual(result.operation_id, operation_id)
        next_host.find_candidate.assert_called_once_with(BASELINE, operation_id)
        next_host.replace_route.assert_not_called()
        next_approval.assert_not_called()

    def test_delayed_restore_reads_fresh_host_evidence_and_requires_separate_approval(self):
        plan = replacement.prepare(self.host)
        self.host.smoke.return_value = False
        with self.assertRaisesRegex(replacement.ReplacementError, '^restore-approval:') as refused:
            self.execute(plan)
        operation_id = refused.exception.operation_id
        self.assertTrue(operation_id)

        restored_host = self.make_host(CANDIDATE.route_dial)
        restored_host.smoke.side_effect = lambda dial, _timeout: dial == ORIGINAL.route_dial
        approved = Mock(return_value=True)
        result = replacement.restore(restored_host, operation_id, approved, journal=self.journal)
        self.assertEqual(result.status, 'restored-original')
        self.assertEqual(restored_host.current_route.return_value, ORIGINAL.route_dial)
        approved.assert_called_once_with(replacement.RestorePlan(plan, CANDIDATE, operation_id))
        self.assertNotEqual(
            approved.call_args.args[0].digest,
            replace(approved.call_args.args[0], operation_id='another-operation').digest,
        )
        self.assertIn(call(CANDIDATE.route_dial, plan.health_timeout), restored_host.smoke.call_args_list)
        restored_host.healthy.assert_any_call(ORIGINAL, plan.health_timeout)
        restored_host.replace_route.assert_called_once_with(
            BASELINE.route_id, CANDIDATE.route_dial, ORIGINAL, operation_id,
        )
        restored_host.create_candidate.assert_not_called()

        with self.assertRaises(replacement.ReplacementError):
            replacement.restore(restored_host, operation_id, approved, journal=self.journal)
        approved.assert_called_once()

    def test_unknown_switch_is_recoverable_only_after_fresh_confirmed_state(self):
        plan = replacement.prepare(self.host)
        self.host.replace_route.side_effect = TimeoutError()
        with self.assertRaisesRegex(replacement.ReplacementError, '^switch:') as uncertain:
            self.execute(plan)
        operation_id = uncertain.exception.operation_id
        recover_host = self.make_host('unexpected:3000')
        approved = Mock(return_value=True)

        with self.assertRaises(replacement.ReplacementError):
            replacement.restore(recover_host, operation_id, approved, journal=self.journal)
        recover_host.current_route.assert_called_with(BASELINE.route_id)
        approved.assert_not_called()
        recover_host.replace_route.assert_not_called()

        recover_host.current_route.return_value = CANDIDATE.route_dial
        recover_host.smoke.side_effect = TimeoutError()
        with self.assertRaises(replacement.ReplacementError):
            replacement.restore(recover_host, operation_id, approved, journal=self.journal)
        approved.assert_not_called()
        recover_host.replace_route.assert_not_called()

        recover_host.smoke.side_effect = lambda dial, _timeout: dial == ORIGINAL.route_dial
        result = replacement.restore(recover_host, operation_id, approved, journal=self.journal)
        self.assertEqual(result.status, 'restored-original')
        approved.assert_called_once_with(replacement.RestorePlan(plan, CANDIDATE, operation_id))
        recover_host.replace_route.assert_called_once_with(
            BASELINE.route_id, CANDIDATE.route_dial, ORIGINAL, operation_id,
        )

    def test_original_route_reconciliation_does_not_require_approval_or_write(self):
        plan = replacement.prepare(self.host)
        self.host.replace_route.side_effect = TimeoutError()
        with self.assertRaisesRegex(replacement.ReplacementError, '^switch:') as uncertain:
            self.execute(plan)
        operation_id = uncertain.exception.operation_id
        fresh_host = self.make_host()
        approved = Mock(return_value=True)

        fresh_host.settle.return_value = False
        with self.assertRaisesRegex(replacement.ReplacementError, '^settle:') as unsettled:
            replacement.restore(fresh_host, operation_id, approved, journal=self.journal)
        self.assertEqual(unsettled.exception.operation_id, operation_id)
        fresh_host.settle.assert_called_once_with(operation_id)
        fresh_host.healthy.assert_not_called()
        fresh_host.smoke.assert_not_called()
        approved.assert_not_called()

        fresh_host.settle.return_value = True
        result = replacement.restore(fresh_host, operation_id, approved, journal=self.journal)
        self.assertEqual(result.status, 'original-verified')
        fresh_host.healthy.assert_called_once_with(ORIGINAL, plan.health_timeout)
        fresh_host.smoke.assert_called_once_with(ORIGINAL.route_dial, plan.health_timeout)
        approved.assert_not_called()
        fresh_host.replace_route.assert_not_called()
        fresh_host.create_candidate.assert_not_called()

    def test_healthy_candidate_after_unknown_switch_is_verified_without_writes(self):
        plan = replacement.prepare(self.host)
        self.host.replace_route.side_effect = TimeoutError()
        with self.assertRaisesRegex(replacement.ReplacementError, '^switch:') as uncertain:
            self.execute(plan)
        fresh_host = self.make_host(CANDIDATE.route_dial)
        approval = Mock(return_value=True)
        outcome = replacement.restore(
            fresh_host, uncertain.exception.operation_id, approval, journal=self.journal,
        )
        self.assertEqual(outcome.status, 'switched')
        fresh_host.healthy.assert_called_once_with(CANDIDATE, plan.health_timeout)
        approval.assert_not_called()
        fresh_host.replace_route.assert_not_called()

    def test_exited_candidate_can_be_restored_after_ambiguous_proxy_response(self):
        plan = replacement.prepare(self.host)
        self.host.smoke.side_effect = TimeoutError()
        with self.assertRaisesRegex(replacement.ReplacementError, '^smoke:') as initial:
            self.execute(plan)
        fresh = self.make_host(CANDIDATE.route_dial)
        approved = Mock(return_value=True)

        def smoke(dial, _timeout):
            if dial == CANDIDATE.route_dial:
                raise TimeoutError()
            return True

        fresh.smoke.side_effect = smoke
        fresh.confirmed_stopped.return_value = False
        with self.assertRaisesRegex(replacement.ReplacementError, '^restore:'):
            replacement.restore(fresh, initial.exception.operation_id, approved, journal=self.journal)
        approved.assert_not_called()
        fresh.replace_route.assert_not_called()

        fresh.confirmed_stopped.return_value = True
        outcome = replacement.restore(fresh, initial.exception.operation_id, approved, journal=self.journal)
        self.assertEqual(outcome.status, 'restored-original')
        fresh.confirmed_stopped.assert_called_with(BASELINE.route_id, CANDIDATE)
        approved.assert_called_once()
        fresh.replace_route.assert_called_once_with(
            BASELINE.route_id, CANDIDATE.route_dial, ORIGINAL, initial.exception.operation_id,
        )
