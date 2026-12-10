from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from frontend_caddy_route import CaddyFrontendRoutes, SERVERS


def upstream(dial):
    return {'handler': 'reverse_proxy', 'upstreams': [{'dial': dial}]}


class CaddyFrontendRoutesTests(unittest.TestCase):
    def setUp(self):
        self.config = {'s': {'routes': [
            upstream('frontend:3000'), upstream('frontend:3000'), upstream('status:3001'),
        ]}}
        self.revision = '"revision-1"'
        self.patch_response = (200, None, b'')
        self.request = Mock(side_effect=self.respond)
        self.routes = CaddyFrontendRoutes(self.request)

    def respond(self, method, path, **_kwargs):
        self.assertEqual(path, SERVERS)
        if method == 'GET':
            return 200, self.revision, json.dumps(self.config).encode()
        self.assertEqual(method, 'PATCH')
        return self.patch_response

    def test_single_conditional_write_preserves_unrelated_routes(self):
        snapshot = self.routes.inspect()
        self.assertTrue(self.routes.replace(snapshot, 'candidate:3000', lambda: True))
        patch = self.request.call_args
        self.assertEqual(patch.args, ('PATCH', SERVERS))
        self.assertEqual(patch.kwargs['headers']['If-Match'], snapshot.revision)
        changed = deepcopy(self.config)
        for route in changed['s']['routes'][:2]:
            route['upstreams'][0]['dial'] = 'candidate:3000'
        self.assertEqual(json.loads(patch.kwargs['body']), changed)
        self.assertEqual(sum(call.args[0] == 'PATCH' for call in self.request.call_args_list), 1)

    def test_changed_revision_or_unhealthy_destination_stops_before_write(self):
        snapshot = self.routes.inspect()
        self.revision = '"revision-2"'
        verify = Mock(return_value=True)
        self.assertFalse(self.routes.replace(snapshot, 'candidate:3000', verify))
        verify.assert_not_called()
        self.assertFalse(self.routes.replace(self.routes.inspect(), 'candidate:3000', lambda: False))
        self.assertTrue(all(call.args[0] == 'GET' for call in self.request.call_args_list))

    def test_concurrent_conflict_is_not_retried(self):
        self.patch_response = (412, None, b'')
        self.assertFalse(self.routes.replace(self.routes.inspect(), 'candidate:3000', lambda: True))
        self.assertEqual(sum(call.args[0] == 'PATCH' for call in self.request.call_args_list), 1)

    def test_unexpected_frontend_route_in_multi_upstream_pool_is_rejected(self):
        pool = upstream('frontend:3000')
        pool['upstreams'].append({'dial': 'standby:3000'})
        self.config['s']['routes'].append(pool)
        with self.assertRaisesRegex(ValueError, 'route set differs'):
            self.routes.inspect()
