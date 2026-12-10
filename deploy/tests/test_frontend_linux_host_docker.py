"""Opt-in native Linux acceptance against a dedicated, labeled Docker daemon."""

from contextlib import ExitStack, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from uuid import uuid4

from test_frontend_replacement_docker import HEALTHCHECK, NODE_SERVER, wait_for

from frontend_caddy_route import SERVERS
from frontend_host_client import HostClient
from frontend_host_service import HostService
from frontend_linux_host import (
    HostProfile,
    LinuxFrontendHost,
    _request,
    container_configuration_sha256,
    route_configuration_sha256,
)
from frontend_replacement import Candidate, prepare
from frontend_replacement_cli import main as replacement_cli


DAEMON_LABEL = 'org.luohao.blog.acceptance=isolated-linux-host'
OPERATION_LABEL = 'org.luohao.blog.replacement-operation'


@unittest.skipUnless(
    sys.platform == 'linux' and os.environ.get('BLOG_LINUX_HOST_DOCKER') == '1',
    'requires explicit native Linux Docker acceptance',
)
class LinuxHostDockerAcceptance(unittest.TestCase):
    def test_registered_cutover_and_restore(self):
        socket = Path(os.environ['BLOG_LINUX_HOST_DOCKER_SOCKET'])
        self.assertTrue(socket.is_absolute() and not socket.is_symlink() and socket.is_socket())
        environment = {key: value for key, value in os.environ.items() if not key.startswith('DOCKER_')}
        environment['DOCKER_BUILDKIT'] = '0'

        def docker(*args):
            result = subprocess.run(
                ['docker', '--host', f'unix://{socket}', *map(str, args)], env=environment,
                capture_output=True, text=True, timeout=45,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()

        daemon = json.loads(docker('info', '--format', '{{json .}}'))
        self.assertEqual(daemon['OSType'], 'linux')
        self.assertIn(DAEMON_LABEL, daemon.get('Labels') or [])
        self.assertEqual(docker('ps', '-aq'), '', 'acceptance requires a dedicated empty Docker daemon')
        docker('image', 'inspect', 'node:24-alpine', 'caddy:2')
        caddy_image = docker('image', 'inspect', '--format', '{{.Id}}', 'caddy:2')

        scope = f'blog-linux-host-{uuid4().hex[:12]}'
        with ExitStack() as cleanup:
            root = Path(cleanup.enter_context(tempfile.TemporaryDirectory(
                prefix=f'{scope}-', dir=os.environ.get('BLOG_LINUX_HOST_DOCKER_SHARED_DIR'),
            ))).resolve()
            network = docker('network', 'create', '--label', f'test={scope}', scope)
            self.assertRegex(network, r'^[0-9a-f]{64}$')
            cleanup.callback(docker, 'network', 'rm', network)

            build = root / 'build'
            build.mkdir()
            (build / 'Dockerfile').write_text(
                'FROM node:24-alpine\nWORKDIR /app\n'
                'COPY index.mjs .output/server/index.mjs\n'
                'CMD ["node", ".output/server/index.mjs"]\n',
            )
            (build / 'index.mjs').write_text(
                NODE_SERVER.replace("const { createServer } = require('node:http');",
                                    "import { createServer } from 'node:http';"),
            )
            image_tag = f'{scope}:fixture'
            docker('build', '--network=none', '--pull=false', '--tag', image_tag, build)
            cleanup.callback(docker, 'image', 'rm', image_tag)
            image = docker('image', 'inspect', '--format', '{{.Id}}', image_tag)

            def start(image_id, suffix, options, *command):
                name = f'{scope}-{suffix}'
                container = docker(
                    'run', '-d', '--pull=never', '--network', network, '--name', name,
                    '--hostname', name, *options, image_id, *command,
                )
                self.assertRegex(container, r'^[0-9a-f]{64}$')
                cleanup.callback(docker, 'rm', '-f', '-v', container)
                return container

            def inspect(container):
                return json.loads(docker('container', 'inspect', container))[0]

            original = start(image, 'original', [
                '--network-alias', 'frontend', '--health-cmd', HEALTHCHECK,
                '--health-interval', '1s', '--health-timeout', '1s', '--health-retries', '2',
            ])
            sentinel = start(image, 'sentinel', [], 'node', '-e', 'setInterval(()=>{},1000)')

            private = root / 'caddy'
            private.mkdir()
            admin, smoke = private / 'admin.sock', private / 'smoke.sock'
            config = private / 'config.json'
            route = {'handle': [{
                'handler': 'reverse_proxy', 'upstreams': [{'dial': 'frontend:3000'}],
                'headers': {'response': {'set': {
                    'X-Blog-Frontend-Upstream': ['{http.reverse_proxy.upstream.address}'],
                }}},
            }]}
            config.write_text(json.dumps({
                'admin': {'listen': 'unix//fixture/admin.sock'},
                'apps': {'http': {'servers': {
                    'public': {'listen': [':8080'], 'routes': [route]},
                    'probe': {'listen': ['unix//fixture/smoke.sock'], 'routes': [route]},
                }}},
            }))
            caddy = start(caddy_image, 'caddy', [
                '--mount', f'type=bind,src={private},dst=/fixture',
                '--tmpfs', '/data', '--tmpfs', '/config',
            ], 'caddy', 'run', '--config', '/fixture/config.json')
            self.assertTrue(wait_for(lambda: admin.is_socket() and smoke.is_socket()))
            for path in (admin, smoke):
                path.chmod(stat.S_IRUSR | stat.S_IWUSR)

            paths = tuple((server, 'routes', 0, 'handle', 0, 'upstreams', 0) for server in ('public', 'probe'))
            status, _, payload = _request(admin, 'GET', SERVERS)
            self.assertEqual(status, 200)
            self.assertTrue(wait_for(lambda: inspect(original)['State']['Health']['Status'] == 'healthy'))
            original_config = inspect(original)
            state = root / 'state'
            state.mkdir(mode=0o700)
            profile = HostProfile(
                environment=scope,
                host_id=daemon['ID'],
                original_id=original,
                image_id=image,
                network_id=network,
                configuration_sha256=container_configuration_sha256(original_config),
                caddy_id=caddy,
                caddy_admin_socket=admin,
                smoke_socket=smoke,
                unrelated_ids=(caddy, sentinel),
                route_paths=paths,
                route_configuration_sha256=route_configuration_sha256(json.loads(payload), paths),
            )
            host = LinuxFrontendHost(profile, state_dir=state, docker_socket=socket)
            initial = docker('ps', '-aq', '--filter', f'network={network}')
            baseline = prepare(host, health_timeout=20).baseline
            self.assertEqual(prepare(host, health_timeout=20).baseline, baseline)
            self.assertEqual(docker('ps', '-aq', '--filter', f'network={network}'), initial)
            self.assertEqual(baseline.original_id, original)
            self.assertEqual(baseline.route_dial, 'frontend:3000')
            status, receipt, content = _request(
                smoke, 'GET', '/health', receipt_header='X-Blog-Frontend-Upstream',
            )
            self.assertEqual(
                (status, receipt, content), (200, f'tcp/{baseline.route_dial}', f'{scope}-original'.encode()),
                docker('logs', caddy) if status != 200 else '',
            )
            self.assertTrue(host.smoke(baseline.route_dial, 5))
            with HostService(state / 'host.sock', host, lambda *_: None, state / 'service.sqlite') as service:
                thread = Thread(target=service.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
                thread.start()
                try:
                    output = StringIO()
                    with redirect_stdout(output):
                        code = replacement_cli(
                            ['preflight'], host=HostClient(state / 'host.sock'), state_dir=state,
                        )
                    self.assertEqual(code, 0, output.getvalue())
                    self.assertEqual(json.loads(output.getvalue())['planId'], prepare(host).digest)
                finally:
                    service.shutdown()
                    thread.join(timeout=5)
            self.assertEqual(docker('ps', '-aq', '--filter', f'network={network}'), initial)
            untouched = {item: inspect(item)['State']['StartedAt'] for item in (original, sentinel, caddy)}
            operation = uuid4().hex
            attempted = False

            def clean_candidate():
                def discover():
                    return docker(
                        'ps', '-aq', '--no-trunc',
                        '--filter', f'label={OPERATION_LABEL}={operation}',
                    ).splitlines()

                # A timed-out Engine create can materialize after its caller returns.
                if attempted:
                    wait_for(discover, timeout=20)
                candidates = discover()
                for identifier in candidates:
                    self.assertRegex(identifier, r'^[0-9a-f]{64}$')
                    record = inspect(identifier)
                    self.assertEqual(record['Name'], f'/blog-frontend-r-{operation}')
                    self.assertEqual(record['Config']['Labels'][OPERATION_LABEL], operation)
                    docker('rm', '-f', '-v', record['Id'])

            cleanup.callback(clean_candidate)
            with host.operation():
                self.assertIsNone(host.find_candidate(baseline, operation))
                attempted = True
                try:
                    candidate = host.create_candidate(baseline, operation)
                except RuntimeError as error:
                    candidate_name = f'blog-frontend-r-{operation}'
                    if docker('ps', '-aq', '--filter', f'label={OPERATION_LABEL}={operation}'):
                        created = inspect(candidate_name)
                        mismatches = {
                            section: sorted(
                                key for key in set(original_config[section]) | set(created[section])
                                if key not in ignored and original_config[section].get(key) != created[section].get(key)
                            )
                            for section, ignored in (
                                ('Config', {'Hostname', 'Image', 'Labels'}),
                                ('HostConfig', {'NetworkMode'}),
                            )
                        }
                        networks = created['NetworkSettings']['Networks']
                        raise AssertionError((
                            mismatches, created['State']['Status'], created['HostConfig']['NetworkMode'],
                            [(name, bool(endpoint['NetworkID']), endpoint.get('Aliases'))
                             for name, endpoint in networks.items()],
                        )) from error
                    raise
                self.assertEqual(candidate.image_id, image)
                self.assertEqual(candidate.configuration_sha256, baseline.configuration_sha256)
                self.assertTrue(host.healthy(candidate, 20))
                self.assertEqual(host.find_candidate(baseline, operation), candidate)
                self.assertTrue(host.replace_route(baseline.route_id, baseline.route_dial, candidate, operation))
                self.assertTrue(host.smoke(candidate.route_dial, 5))

            docker('stop', '-t', '1', candidate.container_id)
            with host.operation():
                self.assertTrue(host.settle(operation))
                self.assertTrue(host.confirmed_stopped(baseline.route_id, candidate))
                original_candidate = Candidate(
                    original, image, baseline.route_dial, baseline.configuration_sha256,
                )
                self.assertTrue(host.replace_route(
                    baseline.route_id, candidate.route_dial, original_candidate, operation,
                ))
                self.assertTrue(host.smoke(baseline.route_dial, 5))
            self.assertEqual(prepare(host).baseline, baseline)
            self.assertEqual({item: inspect(item)['State']['StartedAt'] for item in untouched}, untouched)


if __name__ == '__main__':
    unittest.main()
