import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import frontend_host_daemon as daemon
from frontend_linux_host import HostProfile


class DaemonRegistrationTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / 'registration.json'
        self.registration = {
            'environment': 'production', 'host_id': 'docker-id', 'original_id': 'a' * 64,
            'image_id': 'sha256:' + 'b' * 64, 'configuration_sha256': 'c' * 64,
            'network_id': 'd' * 64, 'caddy_id': 'e' * 64, 'caddy_admin_socket': '/run/proxy/admin',
            'smoke_socket': '/run/proxy/smoke', 'smoke_host': 'caddy', 'unrelated_ids': ['e' * 64],
            'route_paths': [['srv0', 'handle', 0], ['srv1', 'handle', 0]],
            'route_configuration_sha256': 'f' * 64,
            'registry_digest': 'ghcr.io/luohao0308/luohao-blog-frontend@sha256:' + '9' * 64,
        }

    def read_registration(self):
        self.path.write_text(json.dumps(self.registration))
        with patch.object(daemon, 'trusted_path') as trust:
            registration = daemon.read_profile(self.path, HostProfile)
        trust.assert_called_once_with(self.path)
        return registration

    def test_profile_binds_production_frontend_to_immutable_registry(self):
        self.assertEqual(self.read_registration().registry_digest, self.registration['registry_digest'])
        for key, value in [
            ('environment', 'development'), ('expected_routes', 1),
            ('registry_digest', 'ghcr.io/other/repo@sha256:' + '9' * 64),
            ('caddy_admin_socket', '../admin'),
        ]:
            with self.subTest(key=key), patch.dict(self.registration, {key: value}):
                with self.assertRaises(ValueError):
                    self.read_registration()

    def test_duplicate_json_fields_rejected(self):
        self.path.write_text('{"environment":"production","environment":"other"}')
        with patch.object(daemon, 'trusted_path'), self.assertRaisesRegex(ValueError, 'duplicate'):
            daemon.read_profile(self.path, HostProfile)


class ProfileDiscoveryTests(unittest.TestCase):
    def test_profile_draft_uses_only_fixed_gets_and_prints_only_pins(self):
        from frontend_host_inspect import inspect_profile

        front_id, caddy_id, net_id = ('a' * 64, 'b' * 64, 'c' * 64)
        image_id = 'sha256:' + 'd' * 64
        service = {'handler': 'reverse_proxy', 'upstreams': [{'dial': 'frontend:3000'}]}

        def observation(_socket, method, path, **kwargs):
            self.assertEqual(method, 'GET')
            if path.endswith('/blog-frontend/json'):
                obj = {'Id': front_id, 'Image': image_id, 'State': {'Health': {'Status': 'healthy'}},
                       'NetworkSettings': {'Networks': {'blog': {'NetworkID': net_id}}},
                       'Config': {'Env': ['SAMPLE=private-test-value']}, 'HostConfig': {}}
            elif path.endswith('/blog-caddy/json'):
                obj = {'Id': caddy_id}
            elif path.startswith('/v1.43/containers/json?'):
                obj = [{'Id': front_id}, {'Id': caddy_id}]
            elif path.startswith('/v1.43/images/'):
                obj = {'Id': image_id, 'RepoDigests': ['ghcr.io/luohao0308/luohao-blog-frontend@' + image_id]}
            elif path == '/config/apps/http/servers':
                obj = {'srv0': {'routes': [service]}, 'srv1': {'routes': [service]}}
            elif path == '/v1.43/info':
                obj = {'ID': 'test-daemon'}
            else:
                self.fail(path)
            return 200, '"rev"', json.dumps(obj).encode()

        with patch('frontend_host_inspect._request', side_effect=observation):
            draft = inspect_profile()
        self.assertEqual(draft['original_id'], front_id)
        self.assertEqual(draft['unrelated_ids'], (caddy_id,))
        self.assertEqual(len(draft['route_paths']), 2)
        self.assertNotIn('private-test-value', json.dumps(draft))
