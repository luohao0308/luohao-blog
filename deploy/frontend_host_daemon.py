"""Entry point for the registered Linux frontend replacement service."""

from dataclasses import fields
import json
import os
from pathlib import Path
import re
import signal
import stat
import sys


CONFIG = Path('/etc/luohao-blog/frontend-host.json')
APPROVAL_KEY = Path('/etc/luohao-blog/frontend-approval.der')
APPROVAL_INBOX = Path('/var/lib/luohao-blog/frontend-approvals')
STATE = Path('/var/lib/luohao-blog/frontend-host')
SOCKET = Path('/run/luohao-blog/frontend-replacement.sock')


def trusted_path(path, directory=False):
    for parent in reversed(path.parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('untrusted parent directory')
    info = path.lstat()
    check = stat.S_ISDIR if directory else stat.S_ISREG
    if not check(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError('untrusted deployment file or directory')


def read_profile(path, profile_type):
    trusted_path(path)
    with path.open('rb') as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError('registration exceeds the size limit')
    def unique_members(pairs):
        tree = dict(pairs)
        if len(tree) != len(pairs):
            raise ValueError('duplicate registration field')
        return tree

    values = json.loads(raw, object_pairs_hook=unique_members)
    if not isinstance(values, dict) or set(values) - {field.name for field in fields(profile_type)}:
        raise ValueError('invalid frontend registration')
    for name in ('caddy_admin_socket', 'smoke_socket'):
        value = Path(values[name])
        if not value.is_absolute() or '..' in value.parts:
            raise ValueError('invalid registered socket path')
        values[name] = value
    values['unrelated_ids'] = tuple(values['unrelated_ids'])
    if 'route_paths' in values:
        values['route_paths'] = tuple(tuple(path) for path in values['route_paths'])
    if (values.get('environment') != 'production'
            or values.get('original_dial', 'frontend:3000') != 'frontend:3000'
            or values.get('expected_routes', 2) != 2
            or values.get('smoke_host') != 'caddy'
            or values['smoke_socket'] == values['caddy_admin_socket']
            or not re.fullmatch(r'ghcr\.io/luohao0308/luohao-blog-frontend@sha256:[a-f0-9]{64}',
                                values.get('registry_digest', ''))):
        raise ValueError('registration requires the production frontend and immutable blog registry digest')
    return profile_type(**values)


def main():
    if os.geteuid() != 0 or not sys.flags.isolated:
        raise ValueError('start the registered service in isolated Python mode as root')
    root = Path(__file__).resolve().parent
    trusted_path(root, directory=True)
    # Python -I excludes the script directory. Only add the root-owned install.
    for name in (
        'frontend_approval', 'frontend_linux_host', 'frontend_host_service',
        'frontend_host_client', 'frontend_replacement', 'frontend_caddy_route', 'frontend_host_inspect',
    ):
        trusted_path(root / (name + '.py'))
    sys.path.insert(0, str(root))
    from frontend_approval import ApprovalVerifier
    from frontend_host_service import HostService
    from frontend_linux_host import HostProfile, LinuxFrontendHost

    if sys.argv[1:] == ['--inspect-profile']:
        from frontend_host_inspect import inspect_profile
        print(json.dumps(inspect_profile(), indent=2))
        return 0
    if sys.argv[1:]:
        raise ValueError('unexpected host arguments')
    profile = read_profile(CONFIG, HostProfile)
    trusted_path(STATE, directory=True)
    os.umask(0o077)
    host = LinuxFrontendHost(profile, state_dir=STATE)
    verify = ApprovalVerifier(APPROVAL_INBOX, APPROVAL_KEY)
    stopping = False

    def stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    with HostService(SOCKET, host, verify, STATE / 'service.sqlite3') as server:
        server.daemon_threads = False
        server.timeout = 0.5
        while not stopping:
            server.handle_request()
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, TypeError, KeyError, ValueError, RuntimeError) as error:
        raise SystemExit(f'frontend host startup failed ({type(error).__name__})') from None
