"""Opt-in real Docker/Caddy acceptance. Creates only ephemeral test containers."""

from contextlib import ExitStack, nullcontext
from datetime import datetime, timedelta, timezone
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import frontend_replacement as replacement


NODE_SERVER = """
const { createServer } = require('node:http');
createServer((req, res) => {
  const health = req.url === '/health';
  res.statusCode = (health && process.env.HOSTNAME.endsWith('-fail-health'))
    || (!health && process.env.HOSTNAME.endsWith('-fail-smoke')) ? 503 : 200;
  res.end(process.env.HOSTNAME);
}).listen(3000, '0.0.0.0');
"""
HEALTHCHECK = (
    "node -e \"fetch('http://127.0.0.1:3000/health').then("
    "r=>{if(!r.ok)process.exit(1)}).catch(()=>process.exit(1))\""
)
ROUTE_PATH = '/config/apps/http/servers/blog/routes/0/handle/0/upstreams/0/dial'


def digest_json(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def docker_local():
    endpoint = subprocess.check_output(
        ['docker', 'context', 'inspect', '--format', '{{.Endpoints.docker.Host}}'],
        text=True, timeout=10,
    ).strip()
    if not endpoint.startswith('unix:///') or not Path(endpoint[7:]).is_socket():
        raise RuntimeError('Docker acceptance requires a local Unix-socket context')
    environment = {k: v for k, v in os.environ.items() if not k.startswith('DOCKER_')}

    def run(*args, data=None):
        return subprocess.run(
            ['docker', '--host', endpoint, *args], text=True, input=data,
            capture_output=True, check=True, timeout=25, env=environment,
        ).stdout.strip()

    return run


def wait_for(check, timeout=18):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.2)
    return False


def request(port, path, method='GET', body=None, headers=None, timeout=3):
    connection = HTTPConnection('127.0.0.1', port, timeout=timeout)
    try:
        connection.request(method, path, body, headers or {})
        response = connection.getresponse()
        return response.status, response.getheader('ETag'), response.read(8192)
    finally:
        connection.close()


class IsolatedHost:
    def __init__(self, cleanup, *, failure=None):
        self.run = docker_local()
        self.cleanup = cleanup
        self.failure = failure
        self.uncertain_operations = set()
        self.creation_attempts = []
        self.route_attempts = []
        self.name = f'blog-replace-test-{uuid4().hex[:12]}'
        number = int(self.name[-4:], 16)
        subnet = f'198.{18 + (number >> 15)}.{(number >> 7) & 255}.{(number & 15) * 16}/28'
        self.network = self.run(
            'network', 'create', '--subnet', subnet,
            '--label', f'org.luohao.blog.acceptance={self.name}', self.name,
        )
        cleanup.callback(self.run, 'network', 'rm', self.network)
        self.image = self.run('image', 'inspect', '--format={{.Id}}', 'node:24-alpine')
        caddy_image = self.run('image', 'inspect', '--format={{.Id}}', 'caddy:2')
        self.original_name = self.name + '-original'
        self.original = self.start_frontend(self.original_name)
        self.sentinel = self.start(self.image, self.name + '-unselected', [], 'node', '-e', 'setInterval(()=>{},1000)')
        temporary = cleanup.enter_context(tempfile.TemporaryDirectory(prefix=self.name))
        self.ledger = Path(temporary) / 'approvals.sqlite'
        self.config = Path(temporary) / 'caddy.json'
        self.config.write_text(json.dumps({
            'admin': {'listen': ':2019', 'config': {'persist': False}},
            'apps': {'http': {'servers': {'blog': {
                'listen': [':8080'],
                'routes': [{'handle': [{
                    'handler': 'reverse_proxy', 'upstreams': [{'dial': f'{self.original_name}:3000'}],
                }]}],
            }}}},
        }))
        self.proxy = self.start(
            caddy_image, self.name + '-proxy',
            ['-p', '127.0.0.1::2019', '-p', '127.0.0.1::8080',
             '--tmpfs', '/data', '--tmpfs', '/config',
             '-v', f'{self.config}:/fixture/caddy.json:ro'],
            'caddy', 'run', '--config', '/fixture/caddy.json',
        )
        self.admin_port = self.port(self.proxy, '2019')
        self.web_port = self.port(self.proxy, '8080')
        if not wait_for(self.initial_ready):
            raise RuntimeError('Initial isolated frontend never became ready')

    def start(self, image, name, options, *command, data=None):
        container = self.run(
            'run', '-d', '--pull=never', '--network', self.network, '--name', name, '--hostname', name,
            '--label', f'org.luohao.blog.acceptance={self.name}', *options, image,
            *command, data=data,
        )
        if not re.fullmatch(r'[0-9a-f]{64}', container):
            raise RuntimeError('Unexpected Docker result')
        self.cleanup.callback(self.run, 'rm', '-f', container)
        return container

    def start_frontend(self, name):
        options = ['--health-cmd', HEALTHCHECK, '--health-interval', '1s',
                   '--health-timeout', '1s', '--health-retries', '2']
        return self.start(self.image, name, options, 'node', '-e', NODE_SERVER)

    def port(self, container, port):
        address = self.run('port', container, f'{port}/tcp')
        match = re.fullmatch(r'127\.0\.0\.1:([0-9]+)', address)
        if not match:
            raise RuntimeError('Isolated fixture must expose loopback only')
        return int(match[1])

    def inspect(self, container):
        return json.loads(self.run('container', 'inspect', container))[0]

    def health(self, container):
        state = self.inspect(container)['State']
        return state['Running'] and state['Health']['Status'] == 'healthy'

    def route(self):
        status, etag, body = request(self.admin_port, ROUTE_PATH)
        if status != 200 or not etag:
            raise RuntimeError('Could not read Caddy route with its ETag')
        return json.loads(body), etag

    def current_route(self, route_id):
        if route_id != self.proxy:
            raise ValueError('Unexpected isolated proxy identity')
        return self.route()[0]

    def replace_route(self, route_id, expected_dial, destination, operation_id):
        if route_id != self.proxy:
            raise ValueError('Unexpected isolated proxy identity')
        dial, etag = self.route()
        if dial != expected_dial or not self.verified_health(destination):
            return False
        self.route_attempts.append(operation_id)
        try:
            status, _, _ = request(
                self.admin_port, ROUTE_PATH, 'PATCH', json.dumps(destination.route_dial),
                {'Content-Type': 'application/json', 'If-Match': etag},
            )
        except Exception:
            self.uncertain_operations.add(operation_id)
            raise
        if status == 412:
            return False
        if status != 200:
            self.uncertain_operations.add(operation_id)
            raise RuntimeError('Caddy route update did not complete')
        return True

    def initial_ready(self):
        try:
            return self.health(self.original) and self.smoke(f'{self.original_name}:3000', 3)
        except (OSError, RuntimeError):
            return False

    def smoke(self, expected_dial, timeout):
        if (self.failure == 'post-switch-loss'
                and expected_dial == f"{getattr(self, 'candidate_name', '')}:3000"
                and not hasattr(self, 'stopped_after_switch')):
            if self.current_route(self.proxy) != expected_dial:
                raise RuntimeError('Fault injection requires the confirmed candidate route')
            self.run('stop', '-t', '1', self.candidate)
            self.stopped_after_switch = self.candidate
        status, _, body = request(self.web_port, '/', timeout=timeout)
        if expected_dial == f"{getattr(self, 'candidate_name', '')}:3000":
            self.candidate_smoke_status = status
        if status not in {200, 503} or body.decode() != expected_dial.split(':')[0]:
            raise RuntimeError('Caddy response did not identify the expected container')
        return status == 200

    def unrelated_fingerprint(self):
        members = [self.inspect(item) for item in (self.sentinel, self.proxy)]
        return digest_json([(m['Id'], m['State']['StartedAt'], m['Image']) for m in members])

    def observe(self):
        original = self.inspect(self.original)
        dial, _ = self.route()
        if dial != f'{self.original_name}:3000' or not self.health(self.original):
            raise ValueError('The fixture original is not the healthy active frontend')
        return replacement.Baseline(
            self.name, 'frontend', original['Id'], original['Image'], self.proxy,
            dial, self.configuration(original), self.unrelated_fingerprint(),
        )

    @staticmethod
    def configuration(inspected):
        config = dict(inspected['Config'])
        config.pop('Hostname')
        return digest_json((config, inspected['HostConfig']))

    def candidate_name_for(self, operation_id):
        if not isinstance(operation_id, str) or not re.fullmatch(r'[0-9a-f]{32}', operation_id):
            raise ValueError('Unexpected replacement operation identity')
        failure = f'-fail-{self.failure}' if self.failure in {'health', 'smoke'} else ''
        return f'fr-{self.name[-12:]}-{operation_id}{failure}'

    def settle(self, operation_id):
        self.candidate_name_for(operation_id)
        return operation_id not in self.uncertain_operations

    def find_candidate(self, baseline, operation_id):
        if baseline.environment != self.name or baseline.original_id != self.original:
            raise ValueError('Candidate lookup must use the fixture baseline')
        if not self.settle(operation_id):
            raise RuntimeError('The fixture cannot confirm mutation settlement')
        name = self.candidate_name_for(operation_id)
        ids = self.run(
            'container', 'ls', '-a', '--no-trunc', '--format={{.ID}}',
            '--filter', f'name=^/{name}$',
            '--filter', f'label=org.luohao.blog.acceptance={self.name}',
        ).splitlines()
        if not ids:
            return None
        if len(ids) != 1:
            raise RuntimeError('Candidate identity is ambiguous')
        observed = self.inspect(ids[0])
        if observed['Name'] != f'/{name}' or observed['Config']['Hostname'] != name:
            raise RuntimeError('Candidate does not match its operation identity')
        return replacement.Candidate(
            observed['Id'], observed['Image'], f'{name}:3000', self.configuration(observed),
        )

    def create_candidate(self, baseline, operation_id):
        if baseline != self.observe():
            raise ValueError('The isolated baseline drifted')
        self.candidate_name = self.candidate_name_for(operation_id)
        self.creation_attempts.append(operation_id)
        try:
            self.candidate = self.start_frontend(self.candidate_name)
        except Exception:
            self.uncertain_operations.add(operation_id)
            raise
        if self.failure == 'lost-create':
            raise TimeoutError('Synchronous Docker create succeeded but its response was not delivered')
        return self.find_candidate(baseline, operation_id)

    def inspect_frontend(self, candidate):
        inspected = self.inspect(candidate.container_id)
        hostname = inspected['Config']['Hostname']
        if (inspected['Id'] != candidate.container_id
                or inspected['Image'] != candidate.image_id
                or f'{hostname}:3000' != candidate.route_dial
                or inspected['Name'] != f'/{hostname}'
                or self.configuration(inspected) != candidate.configuration_sha256):
            raise ValueError('Container identity or configuration changed')
        return inspected['State']

    def verified_health(self, candidate):
        state = self.inspect_frontend(candidate)
        return bool(state['Running'] and state['Health']['Status'] == 'healthy')

    def confirmed_stopped(self, route_id, candidate):
        if route_id != self.proxy:
            return False
        route = self.route()
        if route[0] != candidate.route_dial:
            return False
        state = self.inspect_frontend(candidate)
        return (state['Status'] == 'exited'
                and state['Running'] is False
                and state['Restarting'] is False
                and self.route() == route)

    def healthy(self, candidate, timeout):
        ready = wait_for(lambda: self.verified_health(candidate), timeout)
        if ready and self.failure == 'loss' and candidate.container_id == self.candidate:
            self.run('stop', '-t', '1', candidate.container_id)
        return ready

    def operation(self):
        return nullcontext()


@unittest.skipUnless(os.environ.get('BLOG_REPLACEMENT_DOCKER') == '1', 'requires explicit local Docker acceptance')
class DockerReplacementAcceptance(unittest.TestCase):
    def fixture(self, failure=None):
        cleanup = self.enterContext(ExitStack())
        return IsolatedHost(cleanup, failure=failure)

    def approve(self, host, expected):
        approval = replacement.VerifiedApproval(
            'isolated-approval', expected.digest, expected.baseline.environment,
            expected.baseline.target, datetime.now(timezone.utc) + timedelta(minutes=2),
        )
        return lambda plan: replacement.consume_verified_approval(host.ledger, approval, plan)

    def assert_no_unselected_change(self, host, plan):
        self.assertEqual(host.unrelated_fingerprint(), plan.baseline.unrelated_sha256)
        self.assertTrue(host.health(host.original))

    def approve_restore(self, host, expected):
        def approve(restore):
            self.assertEqual(restore.replacement, expected)
            self.assertEqual(host.route()[0], restore.candidate.route_dial)
            approval = replacement.VerifiedApproval(
                'isolated-restore', restore.digest, expected.baseline.environment,
                expected.baseline.target, datetime.now(timezone.utc) + timedelta(minutes=2),
            )
            return replacement.consume_verified_approval(host.ledger, approval, restore)

        return approve

    def test_switch_to_healthy_same_image(self):
        host = self.fixture()
        plan = replacement.prepare(host)
        self.assertFalse(hasattr(host, 'candidate'))
        outcome = replacement.execute(host, plan, self.approve(host, plan), journal=host.ledger)
        self.assertEqual(outcome.status, 'switched')
        self.assertEqual(host.route()[0], f'{host.candidate_name}:3000')
        self.assertEqual(host.inspect(host.candidate)['Image'], plan.baseline.image_id)
        self.assert_no_unselected_change(host, plan)

    def test_candidate_health_failure_leaves_original_route(self):
        host = self.fixture('health')
        plan = replacement.prepare(host, health_timeout=5)
        with self.assertRaises(replacement.ReplacementError):
            replacement.execute(host, plan, self.approve(host, plan), journal=host.ledger)
        self.assertEqual(host.route()[0], plan.baseline.route_dial)
        self.assert_no_unselected_change(host, plan)

    def test_candidate_loss_immediately_before_switch_leaves_original_route(self):
        host = self.fixture('loss')
        plan = replacement.prepare(host)
        with self.assertRaises(replacement.ReplacementError) as failure:
            replacement.execute(host, plan, self.approve(host, plan), journal=host.ledger)
        self.assertEqual(failure.exception.phase, 'switch')
        self.assertFalse(host.health(host.candidate))
        self.assertEqual(host.route()[0], plan.baseline.route_dial)
        self.assert_no_unselected_change(host, plan)

    def test_lost_create_response_preserves_original_route_and_candidate_identity(self):
        host = self.fixture('lost-create')
        plan = replacement.prepare(host)
        with self.assertRaises(replacement.ReplacementError) as failure:
            replacement.execute(host, plan, self.approve(host, plan), journal=host.ledger)
        self.assertEqual(failure.exception.phase, 'create')
        operation_id = failure.exception.operation_id
        self.assertTrue(host.settle(operation_id))
        candidate = host.find_candidate(plan.baseline, operation_id)
        self.assertEqual(candidate.container_id, host.candidate)

        def unexpected_approval(_):
            self.fail('Read-only recovery requested a mutation approval')

        result = replacement.restore(host, operation_id, unexpected_approval, journal=host.ledger)
        self.assertEqual(result.status, 'original-verified')
        self.assertEqual(result.candidate, candidate)
        self.assertEqual(host.current_route(plan.baseline.route_id), plan.baseline.route_dial)
        self.assertEqual(host.creation_attempts, [operation_id])
        self.assertEqual(host.route_attempts, [])
        self.assert_no_unselected_change(host, plan)

    def test_post_switch_failure_restores_original(self):
        host = self.fixture('smoke')
        plan = replacement.prepare(host)
        outcome = replacement.execute(
            host, plan, self.approve(host, plan),
            journal=host.ledger, consume_restore_approval=self.approve_restore(host, plan),
        )
        self.assertEqual(outcome.status, 'restored-original')
        self.assertEqual(host.route()[0], plan.baseline.route_dial)
        self.assertTrue(host.smoke(plan.baseline.route_dial, 5))
        self.assert_no_unselected_change(host, plan)

    def test_post_switch_candidate_exit_and_caddy_502_restore_with_approval(self):
        host = self.fixture('post-switch-loss')
        plan = replacement.prepare(host)
        approved = []

        def approve(restore):
            self.assertEqual(host.candidate_smoke_status, 502)
            self.assertEqual(host.stopped_after_switch, restore.candidate.container_id)
            self.assertTrue(host.confirmed_stopped(plan.baseline.route_id, restore.candidate))
            approved.append(restore.digest)
            return self.approve_restore(host, plan)(restore)

        outcome = replacement.execute(
            host, plan, self.approve(host, plan), journal=host.ledger,
            consume_restore_approval=approve,
        )
        self.assertEqual(outcome.status, 'restored-original')
        self.assertEqual(len(approved), 1)
        self.assertEqual(len(host.route_attempts), 2)
        self.assertEqual(host.current_route(plan.baseline.route_id), plan.baseline.route_dial)
        self.assertTrue(host.smoke(plan.baseline.route_dial, 5))
        self.assert_no_unselected_change(host, plan)

    def test_confirmed_smoke_failure_can_restore_with_later_approval(self):
        host = self.fixture('smoke')
        plan = replacement.prepare(host)
        with self.assertRaises(replacement.ReplacementError) as failure:
            replacement.execute(host, plan, self.approve(host, plan), journal=host.ledger)
        self.assertTrue(failure.exception.operation_id)
        self.assertEqual(host.route()[0], f'{host.candidate_name}:3000')
        result = replacement.restore(
            host, failure.exception.operation_id, self.approve_restore(host, plan), journal=host.ledger,
        )
        self.assertEqual(result.status, 'restored-original')
        self.assertEqual(host.route()[0], plan.baseline.route_dial)
        self.assertTrue(host.smoke(plan.baseline.route_dial, 5))
        self.assert_no_unselected_change(host, plan)
