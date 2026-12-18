"""Narrow adapter contract checks without production endpoints."""

from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from frontend_caddy_route import RouteSnapshot
from frontend_linux_host import HostProfile, LinuxFrontendHost, container_configuration_sha256


OPERATION = "e" * 32
NAME = f"blog-frontend-r-{OPERATION}"
SERVERS = {"site": {"routes": [{"handler": "reverse_proxy", "upstreams": [{"dial": "frontend:3000"}]}]}}
ROUTES = (("site", "routes", 0, "upstreams", 0),)


def frontend(*, network_id="c" * 64, mode="blog", state="exited"):
    return {
        "Id": "a" * 64,
        "Image": "sha256:" + "b" * 64,
        "Name": f"/{NAME}",
        "Config": {
            "Cmd": ["node", ".output/server/index.mjs"],
            "Entrypoint": ["docker-entrypoint.sh"],
            "WorkingDir": "/app",
            "Labels": {"org.luohao.blog.replacement-operation": OPERATION},
            "Hostname": NAME,
            "Env": ["NUXT_PUBLIC_CHAT_MASCOT_SRC=/mascot.png", "NUXT_PUBLIC_ANALYTICS_ENABLED=false"],
            "Healthcheck": {"Test": ["CMD", "fixture"]},
        },
        "HostConfig": {"NetworkMode": mode},
        "NetworkSettings": {"Networks": {"blog": {"NetworkID": network_id, "Aliases": [NAME]}}},
        "State": {"Status": state, "Running": False, "Restarting": False},
    }


class LinuxHostTests(unittest.TestCase):
    def profile(self):
        from frontend_linux_host import route_configuration_sha256

        return HostProfile(
            environment="isolated", host_id="test-daemon", original_id="a" * 64,
            image_id="sha256:" + "b" * 64, configuration_sha256=container_configuration_sha256(frontend()),
            network_id="c" * 64, caddy_id="d" * 64, caddy_admin_socket=Path("/fiction/admin.sock"),
            smoke_socket=Path("/fiction/smoke.sock"), unrelated_ids=("d" * 64,),
            route_paths=ROUTES, route_configuration_sha256=route_configuration_sha256(SERVERS, ROUTES),
            expected_routes=1,
        )

    def setUp(self):
        self.state = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.host = LinuxFrontendHost(self.profile(), state_dir=self.state)

    def test_mutation_settlement_is_durable_and_unknown_cannot_repeat(self):
        self.host._daemon = Mock()
        with self.host.operation():
            with self.host._mutation(OPERATION, "create"):
                self.assertFalse(self.host.settle(OPERATION))
            self.assertTrue(self.host.settle(OPERATION))
            with self.assertRaises(TimeoutError):
                with self.host._mutation(OPERATION, "start"):
                    raise TimeoutError
        restarted = LinuxFrontendHost(self.profile(), state_dir=self.state)
        restarted._daemon = Mock()
        with restarted.operation():
            self.assertFalse(restarted.settle(OPERATION))

    def test_created_container_requires_registered_network_mode(self):
        candidate = frontend(network_id="", state="created")
        self.host._check_container(candidate, f"{NAME}:3000", creating_on="blog")
        with self.assertRaises(RuntimeError):
            self.host._check_container(candidate, f"{NAME}:3000")
        with self.assertRaises(RuntimeError):
            self.host._check_container(candidate, f"{NAME}:3000", creating_on="other")

    def test_production_requires_immutable_registry_evidence(self):
        with self.assertRaises(ValueError):
            LinuxFrontendHost(replace(self.profile(), environment="production"), state_dir=self.state)

    def test_oom_killer_default_is_normalized_but_cannot_be_disabled(self):
        candidate = frontend()
        default = container_configuration_sha256(candidate)
        candidate["HostConfig"]["OomKillDisable"] = False
        self.assertEqual(container_configuration_sha256(candidate), default)
        candidate["HostConfig"]["OomKillDisable"] = None
        self.assertEqual(container_configuration_sha256(candidate), default)
        candidate["HostConfig"]["OomKillDisable"] = True
        self.assertNotEqual(container_configuration_sha256(candidate), default)
        with self.assertRaises(RuntimeError):
            self.host._check_container(candidate, f"{NAME}:3000")

    def test_smoke_receipt_must_match_the_pinned_route(self):
        route = RouteSnapshot(ROUTES, f"{NAME}:3000", "etag")
        self.host._route = Mock(return_value=route)
        with patch("frontend_linux_host._request", return_value=(200, f"tcp/{route.dial}", b"ok")):
            self.assertTrue(self.host.smoke(route.dial, 3))
        with patch("frontend_linux_host._request", return_value=(503, f"tcp/{route.dial}", b"down")):
            self.assertFalse(self.host.smoke(route.dial, 3))
        for wrong_receipt in ("tcp/unrelated:3000", f"udp/{route.dial}", route.dial):
            with self.subTest(wrong_receipt=wrong_receipt):
                with patch("frontend_linux_host._request", return_value=(200, wrong_receipt, b"ok")):
                    with self.assertRaises(RuntimeError):
                        self.host.smoke(route.dial, 3)

    def test_only_definitely_rejected_restore_may_be_reissued(self):
        from frontend_replacement import Candidate

        profile = self.host.profile
        original = Candidate(profile.original_id, profile.image_id, profile.original_dial,
                             profile.configuration_sha256)
        current = f"{NAME}:3000"
        self.host._daemon = Mock()
        self.host._route = Mock(return_value=RouteSnapshot(ROUTES, current, '"revision"'))
        self.host._routes.replace = Mock(side_effect=[False, True])
        with self.host.operation():
            self.assertFalse(self.host.replace_route(self.host._route_id, current, original, OPERATION))
            self.assertTrue(self.host.replace_route(self.host._route_id, current, original, OPERATION))
            with self.assertRaisesRegex(RuntimeError, "previous restore"):
                self.host.replace_route(self.host._route_id, current, original, OPERATION)
        self.assertEqual(self.host._routes.replace.call_count, 2)

    def test_network_inventory_rejects_an_unregistered_container(self):
        profile = self.profile()
        rows = [{"Id": profile.original_id}, {"Id": profile.caddy_id}, {"Id": "f" * 64}]
        self.host._engine = Mock(return_value=(200, rows))
        with self.assertRaises(RuntimeError):
            self.host.unrelated_fingerprint()


if __name__ == "__main__":
    unittest.main()
