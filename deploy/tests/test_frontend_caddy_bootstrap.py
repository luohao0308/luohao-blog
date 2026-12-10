"""Validate the offline transformer and its private smoke listener."""

from contextlib import ExitStack, redirect_stderr
from copy import deepcopy
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from test_frontend_replacement_docker import docker_local, wait_for
from frontend_caddy_bootstrap import SMOKE_HEADER, main, transform


SOCKET_DIR = '/run/frontend-bootstrap'
OPTIONS = {
    'primary_host': 'example.test',
    'admin_socket': f'{SOCKET_DIR}/admin.sock',
    'smoke_socket': f'{SOCKET_DIR}/smoke.sock',
}
NODE_REQUEST = """
const {request} = require('node:http');
const options = JSON.parse(process.argv[1]);
const hold = request(options, response => {
  console.log(JSON.stringify([response.statusCode, response.headers]));
  response.resume();
});
hold.setTimeout(2000, () => hold.destroy());
hold.end();
"""


def route(host, dial='frontend:3000'):
    return {
        'terminal': True,
        'match': [{'host': [host]}],
        'handle': [{'handler': 'subroute', 'routes': [
            {'handle': [{'handler': 'reverse_proxy', 'upstreams': [{'dial': dial}]}]},
        ]}],
    }


def fixture():
    return {'apps': {'http': {'servers': {
        'public': {'listen': [':443'], 'routes': [route('example.test'), route('status.example.test', 'kuma:3001')]},
        'plain': {'listen': [':80'], 'routes': [route('caddy')]},
    }}}}


class BootstrapTests(unittest.TestCase):
    def test_preserves_existing_routes_and_scopes_receipt_to_private_socket(self):
        before = fixture()
        result = transform(before, **OPTIONS)
        self.assertEqual(before, fixture())
        self.assertEqual(result.pop('admin'), {'listen': f'unix/{OPTIONS["admin_socket"]}|0600'})
        modified = result['apps']['http']['servers']['plain']
        self.assertEqual(modified['listen'].pop(), f'unix/{OPTIONS["smoke_socket"]}|0600')
        receipt = modified['routes'][0]['handle'][0]['routes'].pop(0)
        self.assertEqual(receipt['match'], [{'vars': {'{http.request.local}': [OPTIONS['smoke_socket']]}}])
        self.assertEqual(set(receipt['handle'][0]['response']['set']), {SMOKE_HEADER})
        self.assertEqual(result, before)

    def test_existing_admin_socket_header_or_unexpected_route_is_refused(self):
        original = fixture()
        configurations = [
            {**original, 'admin': {'listen': 'localhost:2019'}},
            {**original, 'logging': {SMOKE_HEADER.lower(): 'custom'}},
        ]
        for mutate in (
            lambda servers: servers['plain']['listen'].append('unix//run/old.sock|0600'),
            lambda servers: servers['plain']['listen'].append('127.0.0.1:8080'),
            lambda servers: servers['plain']['routes'].append(route('other.example.test')),
            lambda servers: servers['plain']['routes'].append(route('*.example.test', 'elsewhere:3000')),
        ):
            variant = deepcopy(original)
            mutate(variant['apps']['http']['servers'])
            configurations.append(variant)
        for config in configurations:
            with self.subTest(config=config), self.assertRaises(ValueError):
                transform(config, **OPTIONS)

    def test_command_writes_only_a_new_private_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'input.json'
            target = root / 'output.json'
            source.write_text(json.dumps(fixture()))
            args = ('--input', str(source), '--output', str(target),
                    '--primary-host', OPTIONS['primary_host'],
                    '--admin-socket', OPTIONS['admin_socket'], '--smoke-socket', OPTIONS['smoke_socket'])
            self.assertEqual(main(args), 0)
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            original = target.read_bytes()
            with redirect_stderr(StringIO()):
                self.assertEqual(main(args), 2)
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(json.loads(source.read_bytes()), fixture())


@unittest.skipUnless(os.environ.get('BLOG_REPLACEMENT_DOCKER') == '1', 'requires explicit local Docker acceptance')
class BootstrapDockerTests(unittest.TestCase):
    def test_live_receipt_is_private_and_existing_http_routing_is_preserved(self):
        run = docker_local()
        caddy_image = run('image', 'inspect', '--format={{.Id}}', 'caddy:2')
        node_image = run('image', 'inspect', '--format={{.Id}}', 'node:24-alpine')
        source = Path(__file__).resolve().parents[1] / 'caddy'
        original = json.loads(run(
            'run', '--rm', '--pull=never', '--network', 'none', '-e', 'SITE_ADDRESS=example.test',
            '-v', f'{source}:/fixture:ro', caddy_image, 'caddy', 'adapt',
            '--config', '/fixture/Caddyfile.domain', '--adapter', 'caddyfile',
        ))
        result = transform(original, **OPTIONS)
        with ExitStack() as cleanup:
            temporary = Path(cleanup.enter_context(tempfile.TemporaryDirectory()))
            config = temporary / 'bootstrap.json'
            config.write_text(json.dumps(result))
            run('run', '--rm', '--pull=never', '--network', 'none', '-v', f'{config}:/fixture.json:ro',
                caddy_image, 'caddy', 'validate', '--config', '/fixture.json')
            # Disable certificate acquisition in the isolated runtime only.
            for server in result['apps']['http']['servers'].values():
                server['automatic_https'] = {'disable': True}
            config.write_text(json.dumps(result))

            name = 'blog-bootstrap-test-' + uuid4().hex[:12]
            number = int(name[-4:], 16)
            subnet = f'198.{18 + (number >> 15)}.{(number >> 7) & 255}.{(number & 15) * 16}/28'
            network = run('network', 'create', '--internal', '--subnet', subnet, name)
            cleanup.callback(run, 'network', 'rm', network)
            volume = run('volume', 'create', name)
            cleanup.callback(run, 'volume', 'rm', volume)
            mount = f'{volume}:{SOCKET_DIR}'
            frontend = run(
                'run', '-d', '--pull=never', '--network', network, '--network-alias', 'frontend',
                '-v', f'{mount}:ro', node_image, 'node', '-e',
                "require('node:http').createServer((_, res) => res.end('ok')).listen(3000, '0.0.0.0')",
            )
            cleanup.callback(run, 'rm', '-f', frontend)
            proxy = run('run', '-d', '--pull=never', '--network', network, '--network-alias', 'caddy',
                        '-v', f'{config}:/fixture.json:ro', '-v', mount,
                        '--tmpfs', '/data', '--tmpfs', '/config', caddy_image,
                        'caddy', 'run', '--config', '/fixture.json')
            cleanup.callback(run, 'rm', '-f', proxy)

            def request(**options):
                return json.loads(run('exec', frontend, 'node', '-e', NODE_REQUEST, json.dumps(options)))

            def ready():
                try:
                    return request(socketPath=OPTIONS['smoke_socket'], path='/health', headers={'Host': 'caddy'})[0] == 200
                except Exception:
                    return False

            self.assertTrue(wait_for(ready), run('logs', proxy))
            self.assertEqual(run('exec', proxy, 'stat', '-c', '%a', OPTIONS['admin_socket'], OPTIONS['smoke_socket']),
                             '600\n600')
            status, headers = request(socketPath=OPTIONS['smoke_socket'], path='/health', headers={'Host': 'caddy'})
            self.assertEqual(status, 200)
            self.assertEqual(headers[SMOKE_HEADER.lower()], 'tcp/frontend:3000')
            status, headers = request(host='caddy', port=80, path='/health', headers={'Host': 'caddy'})
            self.assertEqual(status, 200)
            self.assertNotIn(SMOKE_HEADER.lower(), headers)
            status, headers = request(host='caddy', port=80, path='/old', headers={'Host': '193.112.128.245'})
            self.assertEqual(status, 308)
            self.assertEqual(headers['location'], 'https://example.test/old')
