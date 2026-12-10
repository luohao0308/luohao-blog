"""Run the actual replacement CLI and client against an isolated Docker/Caddy host."""

from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from uuid import uuid4

from test_frontend_replacement_docker import IsolatedHost, replacement
from frontend_host_client import HostClient
from frontend_host_service import HostService
import frontend_replacement_cli as cli


class VerifiedGrants:
    def __init__(self):
        self.grants = {}

    def approve(self, grant_id, plan):
        approval = replacement.VerifiedApproval(
            grant_id, plan.digest, plan.baseline.environment, plan.baseline.target,
            datetime.now(timezone.utc) + timedelta(minutes=2),
        )
        self.grants[grant_id] = (plan, approval)

    def verify(self, grant_id, plan):
        expected, approval = self.grants.get(grant_id, (None, None))
        return approval if plan == expected else None


@unittest.skipUnless(os.environ.get('BLOG_REPLACEMENT_DOCKER') == '1', 'requires explicit local Docker acceptance')
class DockerReplacementCLI(unittest.TestCase):
    def fixture(self, failure=None):
        cleanup = self.enterContext(ExitStack())
        host = IsolatedHost(cleanup, failure=failure)
        directory = Path(cleanup.enter_context(TemporaryDirectory(prefix='blog-cli-', dir='/tmp'))).resolve()
        socket_path = directory / 'host.sock'
        state = directory / 'state'
        state.mkdir(mode=0o700)
        grants = VerifiedGrants()
        gateway = cleanup.enter_context(HostService(socket_path, host, grants.verify, directory / 'host.sqlite'))
        thread = Thread(target=gateway.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        cleanup.callback(thread.join, 5)
        cleanup.callback(gateway.shutdown)
        return host, grants, HostClient(socket_path), state

    def invoke(self, client, state, *args):
        output = StringIO()
        with redirect_stdout(output):
            code = cli.main(args, host=client, state_dir=state)
        return code, json.loads(output.getvalue())

    def test_preflight_denial_and_approved_cutover(self):
        host, grants, client, state = self.fixture()
        expected = replacement.prepare(host)
        code, prepared = self.invoke(client, state, 'preflight')
        self.assertEqual(code, 0)
        self.assertEqual(prepared['status'], 'prepared')
        self.assertEqual(prepared['planId'], expected.digest)
        self.assertEqual(host.creation_attempts, [])
        self.assertEqual(host.route_attempts, [])

        command = ('execute', '--plan-id', prepared['planId'], '--grant-id', 'cli-switch')
        code, blocked = self.invoke(client, state, *command)
        self.assertEqual(code, 2)
        self.assertEqual(blocked['phase'], 'approval')
        self.assertEqual(host.creation_attempts, [])
        self.assertEqual(host.route_attempts, [])

        grants.approve('cli-switch', expected)
        code, switched = self.invoke(client, state, *command)
        self.assertEqual(code, 0, switched)
        self.assertEqual(switched['status'], 'switched')
        self.assertEqual(host.creation_attempts, [switched['operationId']])
        self.assertEqual(host.route_attempts, [switched['operationId']])
        self.assertEqual(host.inspect(host.candidate)['Image'], expected.baseline.image_id)
        self.assertTrue(host.smoke(f'{host.candidate_name}:3000', 5))
        self.assertTrue(host.health(host.original))
        self.assertEqual(host.unrelated_fingerprint(), expected.baseline.unrelated_sha256)

    def test_later_approval_restores_through_cli(self):
        host, grants, client, state = self.fixture('smoke')
        expected = replacement.prepare(host)
        code, prepared = self.invoke(client, state, 'preflight')
        self.assertEqual(code, 0)
        grants.approve('cli-switch', expected)
        code, pending = self.invoke(
            client, state, 'execute', '--plan-id', prepared['planId'], '--grant-id', 'cli-switch',
        )
        self.assertEqual(code, 2)
        self.assertEqual(pending['phase'], 'restore-approval')
        operation_id = pending['operationId']
        self.assertEqual(host.route()[0], f'{host.candidate_name}:3000')
        candidate = host.find_candidate(expected.baseline, operation_id)
        grants.approve('cli-restore', replacement.RestorePlan(expected, candidate, operation_id))
        code, restored = self.invoke(
            client, state, 'restore', '--operation-id', operation_id, '--grant-id', 'cli-restore',
        )
        self.assertEqual(code, 0)
        self.assertEqual(restored['status'], 'restored-original')
        self.assertEqual(restored['operationId'], operation_id)
        self.assertTrue(host.smoke(expected.baseline.route_dial, 5))
        self.assertEqual(host.creation_attempts, [operation_id])
        self.assertEqual(host.route_attempts, [operation_id, operation_id])
        self.assertTrue(host.health(host.original))
        self.assertEqual(host.unrelated_fingerprint(), expected.baseline.unrelated_sha256)

    def test_locked_rpc_session_without_grant_cannot_mutate_the_host(self):
        host, _, client, _ = self.fixture()
        before = host.observe()
        original = replacement.Candidate(
            before.original_id, before.image_id, before.route_dial, before.configuration_sha256,
        )
        with self.assertRaises(RuntimeError):
            with client.operation():
                self.assertEqual(client.observe(), before)
                client.create_candidate(before, uuid4().hex)
        with self.assertRaises(RuntimeError):
            with client.operation():
                client.replace_route(before.route_id, before.route_dial, original, uuid4().hex)
        self.assertEqual(host.observe(), before)
        self.assertEqual(host.creation_attempts, [])
        self.assertEqual(host.route_attempts, [])
