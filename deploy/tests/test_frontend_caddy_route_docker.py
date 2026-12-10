"""Opt-in real Caddy acceptance for atomic, durable multi-route changes."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from uuid import uuid4

from test_frontend_replacement_docker import NODE_SERVER, docker_local, request, wait_for

import frontend_caddy_route


@unittest.skipUnless(os.environ.get('BLOG_REPLACEMENT_DOCKER') == '1', 'requires explicit local Docker acceptance')
class CaddyRouteDockerAcceptance(unittest.TestCase):
    def test_single_revision_changes_both_routes_and_survives_resume(self):
        cleanup = self.enterContext(ExitStack())
        run = docker_local()
        scope = f'blog-caddy-route-test-{uuid4().hex[:12]}'
        number = int(scope[-4:], 16)
        subnet = f'198.{18 + (number >> 15)}.{(number >> 7) & 255}.{(number & 15) * 16}/28'
        network = run(
            'network', 'create', '--subnet', subnet,
            '--label', f'org.luohao.blog.acceptance={scope}', scope,
        )
        cleanup.callback(run, 'network', 'rm', network)
        state = run('volume', 'create', '--label', f'org.luohao.blog.acceptance={scope}', scope)
        cleanup.callback(run, 'volume', 'rm', state)
        node = run('image', 'inspect', '--format={{.Id}}', 'node:24-alpine')
        caddy = run('image', 'inspect', '--format={{.Id}}', 'caddy:2')

        def start(image, suffix, options, *args):
            name = f'{scope}-{suffix}'
            container = run(
                'run', '-d', '--pull=never', '--network', network, '--name', name, '--hostname', name,
                '--label', f'org.luohao.blog.acceptance={scope}', *options, image, *args,
            )
            self.assertRegex(container, r'^[0-9a-f]{64}$')
            cleanup.callback(run, 'rm', '-f', container)
            return container

        def port(container, internal):
            address = run('port', container, f'{internal}/tcp')
            match = re.fullmatch(r'127\.0\.0\.1:([0-9]+)', address)
            self.assertIsNotNone(match)
            return int(match[1])

        for suffix, alias in [('original', 'frontend'), ('candidate', 'candidate'), ('unrelated', 'unrelated')]:
            start(node, suffix, ['--network-alias', alias], 'node', '-e', NODE_SERVER)

        def reverse_proxy(path, upstream):
            return {
                'match': [{'path': [path]}],
                'handle': [{'handler': 'reverse_proxy', 'upstreams': [{'dial': upstream}]}],
            }

        directory = cleanup.enter_context(tempfile.TemporaryDirectory(prefix=scope))
        configuration = Path(directory) / 'caddy.json'
        configuration.write_text(json.dumps({
            'admin': {'listen': ':2019'},
            'apps': {'http': {'servers': {'blog': {
                'listen': [':8080'],
                'routes': [
                    reverse_proxy('/primary', 'frontend:3000'),
                    reverse_proxy('/secondary', 'frontend:3000'),
                    reverse_proxy('/unrelated', 'unrelated:3000'),
                ],
            }}}},
        }))

        proxy_options = [
            '-p', '127.0.0.1::2019', '-p', '127.0.0.1::8080',
            '--tmpfs', '/data', '-v', f'{state}:/config',
        ]
        first = start(
            caddy, 'proxy', proxy_options + ['-v', f'{configuration}:/fixture/caddy.json:ro'],
            'caddy', 'run', '--config', '/fixture/caddy.json',
        )

        def routes(container):
            admin = port(container, '2019')
            def send(method, path, body=None, headers=None):
                requests.append((method, path))
                return request(admin, path, method=method, body=body, headers=headers)

            return frontend_caddy_route.CaddyFrontendRoutes(send, expected_count=2)

        def serving(container, upstream):
            web = port(container, '8080')
            def matches():
                for path, suffix in [('/primary', upstream), ('/secondary', upstream), ('/unrelated', 'unrelated')]:
                    try:
                        status, _, body = request(web, path)
                    except OSError:
                        return False
                    if status != 200 or body != f'{scope}-{suffix}'.encode():
                        return False
                return True

            return wait_for(matches)

        requests = []
        self.assertTrue(serving(first, 'original'))
        current = routes(first)
        before = current.inspect()
        self.assertEqual(len(before.paths), 2)
        self.assertEqual(before.dial, 'frontend:3000')
        self.assertTrue(current.replace(before, 'candidate:3000', lambda: True))
        self.assertTrue(serving(first, 'candidate'))
        self.assertEqual(current.inspect(before.paths).dial, 'candidate:3000')
        self.assertEqual(
            [entry for entry in requests if entry[0] == 'PATCH'],
            [('PATCH', '/config/apps/http/servers')],
        )

        run('stop', '-t', '1', first)
        resumed = start(caddy, 'resumed', proxy_options, 'caddy', 'run', '--resume')
        self.assertTrue(serving(resumed, 'candidate'))
        self.assertEqual(routes(resumed).inspect(before.paths).dial, 'candidate:3000')
