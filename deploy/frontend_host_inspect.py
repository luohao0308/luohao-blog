"""Read-only proposal of the production pins. Operators register the reviewed result."""

from dataclasses import asdict
import json
from pathlib import Path
from urllib.parse import urlencode

from frontend_caddy_route import CaddyFrontendRoutes
from frontend_linux_host import (
    HostProfile, _request, container_configuration_sha256, route_configuration_sha256,
)


def inspect_profile():
    docker = Path('/run/docker.sock')
    admin = Path('/run/luohao-blog-caddy/admin.sock')
    smoke = Path('/run/luohao-blog-caddy/smoke.sock')

    def get_json(path):
        code, _, data = _request(docker, 'GET', '/v1.43' + path, docker=True)
        if code != 200:
            raise ValueError('Docker observation was not confirmed')
        return json.loads(data)

    original = get_json('/containers/blog-frontend/json')
    caddy = get_json('/containers/blog-caddy/json')
    networks = original['NetworkSettings']['Networks']
    if len(networks) != 1 or original['State'].get('Health', {}).get('Status') != 'healthy':
        raise ValueError('original frontend has an unsupported network or health state')
    network = next(iter(networks.values()))['NetworkID']
    members = get_json('/containers/json?' + urlencode({'all': '1', 'filters': json.dumps({'network': [network]})}))
    identifiers = {row['Id'] for row in members}
    if not {caddy['Id'], original['Id']}.issubset(identifiers):
        raise ValueError('frontend and Caddy must belong to the same registered network')
    image = get_json('/images/' + original['Image'] + '/json')
    digests = [d for d in (image.get('RepoDigests') or []) if d.startswith('ghcr.io/luohao0308/luohao-blog-frontend@sha256:')]
    if len(digests) != 1 or image['Id'] != original['Image']:
        raise ValueError('unable to bind an unambiguous frontend registry digest')

    captured = {}
    def read_routes(method, path):
        if method != 'GET':
            raise ValueError('registration discovery only supports observations')
        status, version, raw = _request(admin, method, path)
        if status == 200:
            captured.update(json.loads(raw))
        return status, version, raw

    route = CaddyFrontendRoutes(read_routes).inspect()
    profile = HostProfile(
        environment='production', host_id=get_json('/info')['ID'],
        original_id=original['Id'], image_id=original['Image'],
        configuration_sha256=container_configuration_sha256(original), network_id=network,
        caddy_id=caddy['Id'], caddy_admin_socket=admin, smoke_socket=smoke,
        unrelated_ids=tuple(sorted(identifiers - {original['Id']})), route_paths=route.paths,
        route_configuration_sha256=route_configuration_sha256(captured, route.paths),
        registry_digest=digests[0], smoke_host='caddy',
    )
    return {**asdict(profile), 'caddy_admin_socket': str(admin), 'smoke_socket': str(smoke)}
