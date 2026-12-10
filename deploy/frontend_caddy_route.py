"""Scoped Caddy configuration changes for a trusted frontend host adapter."""

from dataclasses import dataclass
import json
import re
from typing import Callable


SERVERS = '/config/apps/http/servers'
ConfigPath = tuple[str | int, ...]
Request = Callable[..., tuple[int, str | None, bytes]]


@dataclass(frozen=True)
class RouteSnapshot:
    paths: tuple[ConfigPath, ...]
    dial: str
    revision: str


def _frontends(value, path=()):
    if isinstance(value, dict):
        if value.get('handler') == 'reverse_proxy':
            upstreams = value.get('upstreams')
            if isinstance(upstreams, list):
                for index, upstream in enumerate(upstreams):
                    if isinstance(upstream, dict) and isinstance(upstream.get('dial'), str):
                        yield path + ('upstreams', index), (upstream, len(upstreams))
        for key, child in sorted(value.items()):
            yield from _frontends(child, path + (key,))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _frontends(child, path + (index,))


class CaddyFrontendRoutes:
    """One conditional write for all known frontend aliases on the same Caddy."""

    def __init__(self, request: Request, original_dial: str = 'frontend:3000', expected_count: int = 2):
        if not self._valid_dial(original_dial) or type(expected_count) is not int or expected_count < 1:
            raise ValueError('invalid frontend route scope')
        self._request = request
        self._original = original_dial
        self._count = expected_count

    @staticmethod
    def _valid_dial(value):
        return isinstance(value, str) and re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?:3000', value)

    def _read(self, paths: tuple[ConfigPath, ...] | None):
        status, revision, body = self._request('GET', SERVERS)
        if status != 200 or not isinstance(revision, str) or not revision.strip():
            raise RuntimeError('Caddy did not return the server configuration and its revision')
        servers = json.loads(body)
        if not isinstance(servers, dict):
            raise ValueError('invalid Caddy servers configuration')
        upstreams = dict(_frontends(servers))
        if paths is None:
            paths = tuple(path for path, (upstream, _) in upstreams.items() if upstream['dial'] == self._original)
        if (len(paths) != self._count or len(set(paths)) != self._count
                or any(path not in upstreams or upstreams[path][1] != 1 for path in paths)):
            raise ValueError('frontend route set differs from the registered configuration')
        dials = {upstreams[path][0]['dial'] for path in paths}
        if len(dials) != 1 or not self._valid_dial(dial := next(iter(dials))):
            raise ValueError('registered frontend routes do not share a valid upstream')
        if {path for path, (upstream, _) in upstreams.items() if upstream['dial'] == dial} != set(paths):
            raise ValueError('active frontend upstream is shared by unregistered routes')
        return RouteSnapshot(paths, dial, revision), servers, upstreams

    def inspect(self, paths: tuple[ConfigPath, ...] | None = None) -> RouteSnapshot:
        return self._read(paths)[0]

    def replace(self, expected: RouteSnapshot, destination_dial: str, verify: Callable[[], bool]) -> bool:
        """Return False only for a known rejection. Transport errors stay unknown."""
        if not self._valid_dial(destination_dial) or destination_dial == expected.dial:
            raise ValueError('invalid replacement frontend upstream')
        snapshot, servers, upstreams = self._read(expected.paths)
        if snapshot != expected:
            return False
        if any(upstream['dial'] == destination_dial for upstream, _ in upstreams.values()):
            raise ValueError('replacement upstream is already used by another route')
        for path in snapshot.paths:
            upstreams[path][0]['dial'] = destination_dial
        payload = json.dumps(servers, separators=(',', ':')).encode('utf-8')
        if verify() is not True:
            return False
        status, _, _ = self._request(
            'PATCH', SERVERS, body=payload,
            headers={'Content-Type': 'application/json', 'If-Match': snapshot.revision},
        )
        if status == 412:
            return False
        if status != 200:
            raise RuntimeError('Caddy route update was not confirmed')
        return True
