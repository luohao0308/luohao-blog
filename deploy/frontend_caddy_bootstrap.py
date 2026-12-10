"""Prepare Caddy registration JSON from this project's adapted Caddyfile.domain."""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
from tempfile import NamedTemporaryFile

from frontend_caddy_route import _frontends


SMOKE_HEADER = 'X-Blog-Frontend-Upstream'
MAX_CONFIG_BYTES = 1024 * 1024
FRONTEND_DIAL = 'frontend:3000'


def _socket_path(value: str) -> str:
    path = PurePosixPath(value)
    if (not path.is_absolute() or path.as_posix() != value or '..' in path.parts
            or not re.fullmatch(r'/[A-Za-z0-9_./-]+\.sock', value) or len(value) > 100):
        raise ValueError('socket path must be a normalized absolute .sock path')
    return value


def _contains_receipt(value) -> bool:
    if isinstance(value, dict):
        return any(_contains_receipt(key) or _contains_receipt(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_contains_receipt(item) for item in value)
    return isinstance(value, str) and value.casefold() == SMOKE_HEADER.casefold()


def _exact_site(servers, host: str, listener: str):
    found = []
    for name, server in servers.items():
        for index, route in enumerate(server['routes']):
            match = route.get('match', [])
            if any(host in condition.get('host', []) for condition in match):
                if (match != [{'host': [host]}] or server['listen'] != [listener]
                        or route.get('terminal') is not True):
                    raise ValueError('frontend site has a custom host matcher or listener')
                found.append((name, index, route))
    if len(found) != 1:
        raise ValueError('expected exactly one route for the frontend site')
    name, index, route = found[0]
    for other in servers[name]['routes']:
        match = other.get('match', [])
        if (len(match) != 1 or set(match[0]) != {'host'}
                or not match[0]['host'] or any('*' in value for value in match[0]['host'])):
            raise ValueError('frontend listener has an overlapping or custom host matcher')
    handlers = route['handle']
    if len(handlers) != 1 or handlers[0].get('handler') != 'subroute':
        raise ValueError('unexpected adapted frontend site structure')
    return (name, 'routes', index, 'handle', 0, 'routes'), handlers[0]['routes']


def transform(config: dict, *, primary_host: str, admin_socket: str, smoke_socket: str) -> dict:
    """Add scoped listeners without rewriting source routes or Caddy files."""
    if (not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', primary_host)
            or '.' not in primary_host or len(primary_host) > 253):
        raise ValueError('expected the DNS name of the canonical HTTPS frontend')
    admin_socket, smoke_socket = _socket_path(admin_socket), _socket_path(smoke_socket)
    if admin_socket == smoke_socket:
        raise ValueError('admin and smoke sockets must be distinct')
    if not isinstance(config, dict) or 'admin' in config or _contains_receipt(config):
        raise ValueError('existing Caddy admin or receipt configuration must be reviewed')
    output = deepcopy(config)
    try:
        servers = output['apps']['http']['servers']
        if any(not isinstance(address, str) or address.startswith('unix')
               for server in servers.values() for address in server['listen']):
            raise ValueError('existing Unix listeners must be reviewed')
        public_path, _ = _exact_site(servers, primary_host, ':443')
        internal_path, internal_routes = _exact_site(servers, 'caddy', ':80')
        upstreams = [(path, count) for path, (upstream, count) in _frontends(servers)
                     if upstream['dial'] == FRONTEND_DIAL]
        if (len(upstreams) != 2 or any(count != 1 for _, count in upstreams)
                or not all(sum(path[:len(site)] == site for path, _ in upstreams) == 1
                           for site in (public_path, internal_path))):
            raise ValueError('frontend dials differ from the two expected site routes')
        servers[internal_path[0]]['listen'].append(f'unix/{smoke_socket}|0600')
        internal_routes.insert(0, {
            'match': [{'vars': {'{http.request.local}': [smoke_socket]}}],
            'handle': [{
                'handler': 'headers',
                'response': {'deferred': True, 'set': {
                    SMOKE_HEADER: ['{http.reverse_proxy.upstream.address}'],
                }},
            }],
        })
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError('expected the Caddyfile.domain adapted JSON structure') from exc
    output['admin'] = {'listen': f'unix/{admin_socket}|0600'}
    return output


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate Caddy configuration field')
    return result


def _load(path: Path) -> dict:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError('Caddy configuration input must be a local regular file')
        raw = source.read(MAX_CONFIG_BYTES + 1)
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError('Caddy configuration exceeds its size limit')
    return json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--primary-host', required=True)
    parser.add_argument('--admin-socket', required=True)
    parser.add_argument('--smoke-socket', required=True)
    args = parser.parse_args(argv)
    try:
        result = transform(_load(args.input), primary_host=args.primary_host,
                           admin_socket=args.admin_socket, smoke_socket=args.smoke_socket)
        payload = json.dumps(result, indent=2, allow_nan=False) + '\n'
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=args.output.parent) as prepared:
            prepared.write(payload)
            prepared.flush()
            os.link(prepared.name, args.output, follow_symlinks=False)
    except (OSError, ValueError, RecursionError) as exc:
        print(f'Caddy bootstrap blocked: {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
