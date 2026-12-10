"""Private Unix-socket service for a registered frontend host and approval verifier."""

from contextlib import ExitStack, closing
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import socketserver
import sqlite3
import stat
from threading import Lock

from frontend_host_client import MAX_MESSAGE
from frontend_replacement import (
    Baseline, Candidate, Plan, RestorePlan, VerifiedApproval,
    _candidate_readiness, _original, _validate_candidate, _validate_plan,
    consume_verified_approval,
)


def _operation_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{32}', value):
        raise ValueError('invalid operation identity')
    return value


def _decode_plan(body):
    if set(body) == {'baseline', 'health_timeout'}:
        plan = Plan(Baseline(**body['baseline']), body['health_timeout'])
        _validate_plan(plan)
        return plan
    if set(body) == {'replacement', 'candidate', 'operation_id'}:
        plan = _decode_plan(body['replacement'])
        if not isinstance(plan, Plan):
            raise ValueError('invalid replacement plan')
        candidate = Candidate(**body['candidate'])
        _validate_candidate(candidate, plan.baseline, 'approval')
        return RestorePlan(plan, candidate, _operation_id(body['operation_id']))
    raise ValueError('invalid approval plan')


class _Session:
    def __init__(self, service):
        self.service = service
        self.host = service.host
        self.forward = None
        self.recovery = None
        self.attempt = None
        self.switch_attempted = False

    def verify(self, grant_id, body):
        if not isinstance(grant_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', grant_id):
            return None
        plan = _decode_plan(body)
        if isinstance(plan, Plan):
            if self.forward is not None or self.recovery is not None or self.host.observe() != plan.baseline:
                return None
        elif self.recovery is not None or (self.attempt is not None and self.attempt[0] != plan.operation_id):
            return None
        elif (not self.service.recorded(plan.operation_id, plan.replacement.digest)
              or not self._matches_recovery(plan)):
            return None
        approval = self.service.verify_approval(grant_id, plan)
        if (not isinstance(approval, VerifiedApproval) or approval.grant_id != grant_id
                or not consume_verified_approval(self.service.ledger, approval, plan)):
            return None
        if isinstance(plan, Plan):
            self.forward = (plan, approval.expires_at)
        else:
            self.recovery = (plan, approval.expires_at)
        return {**asdict(approval), 'expires_at': approval.expires_at.isoformat()}

    def _matches_recovery(self, plan):
        baseline = plan.baseline
        return (
            self.host.settle(plan.operation_id) is True
            and self.host.find_candidate(baseline, plan.operation_id) == plan.candidate
            and self.host.current_route(baseline.route_id) == plan.candidate.route_dial
            and self.host.unrelated_fingerprint() == baseline.unrelated_sha256
            and _candidate_readiness(self.host, baseline, plan.candidate, plan.replacement.health_timeout) is False
        )

    def create(self, body, operation_id):
        operation_id = _operation_id(operation_id)
        baseline = Baseline(**body)
        if (self.forward is None or self.attempt is not None
                or self.forward[0].baseline != baseline or self.host.observe() != baseline
                or self.forward[1] <= datetime.now(timezone.utc)):
            raise PermissionError('candidate creation lacks a current approved plan')
        self.service.record(operation_id, self.forward[0].digest)
        if self.forward[1] <= datetime.now(timezone.utc):
            raise PermissionError('candidate creation approval expired')
        self.attempt = (operation_id, None)
        candidate = self.host.create_candidate(baseline, operation_id)
        _validate_candidate(candidate, baseline, 'create')
        self.attempt = (operation_id, candidate)
        return candidate

    def replace(self, route_id, expected, body, operation_id):
        operation_id = _operation_id(operation_id)
        destination = Candidate(**body)
        if self.recovery is not None:
            plan, expires = self.recovery
            baseline = plan.baseline
            approved = (
                plan.operation_id == operation_id and baseline.route_id == route_id
                and plan.candidate.route_dial == expected and destination == _original(baseline)
                and self._matches_recovery(plan) and expires > datetime.now(timezone.utc)
            )
            if not approved:
                raise PermissionError('route restoration differs from the approved operation')
            self.recovery = None
        elif self.forward is not None and self.attempt is not None and not self.switch_attempted:
            plan, expires = self.forward
            baseline = plan.baseline
            if (self.attempt != (operation_id, destination) or route_id != baseline.route_id
                    or expected != baseline.route_dial or self.host.observe() != baseline
                    or expires <= datetime.now(timezone.utc)):
                raise PermissionError('route switch differs from the approved operation')
            self.switch_attempted = True
        else:
            raise PermissionError('route write lacks an approved operation')
        return self.host.replace_route(route_id, expected, destination, operation_id)

    def dispatch(self, method, args):
        host = self.host
        if method == 'observe' and not args:
            return host.observe()
        if method == 'unrelated_fingerprint' and not args:
            return host.unrelated_fingerprint()
        if method == 'verify_approval':
            return self.verify(*args)
        if method == 'create_candidate':
            return self.create(*args)
        if method == 'replace_route':
            return self.replace(*args)
        if method == 'settle':
            return host.settle(_operation_id(*args))
        if method == 'find_candidate':
            baseline, operation_id = args
            return host.find_candidate(Baseline(**baseline), _operation_id(operation_id))
        if method == 'healthy':
            candidate, timeout = args
            return host.healthy(Candidate(**candidate), _timeout(timeout))
        if method == 'current_route':
            return host.current_route(*args)
        if method == 'confirmed_stopped':
            route_id, candidate = args
            return host.confirmed_stopped(route_id, Candidate(**candidate))
        if method == 'smoke':
            dial, timeout = args
            timeout = _timeout(timeout)
            try:
                return host.smoke(dial, timeout)
            except (OSError, RuntimeError):
                # The probe is read-only. Keep the locked session available for
                # independent Docker exit evidence when Caddy cannot identify a response.
                return None
        raise ValueError('unsupported host request')


def _timeout(value):
    if type(value) is not int or not 1 <= value <= 120:
        raise ValueError('invalid probe timeout')
    return value


class _Connection(socketserver.StreamRequestHandler):
    timeout = 180

    def handle(self):
        session = None
        with ExitStack() as operation:
            try:
                while raw := self.rfile.readline(MAX_MESSAGE + 1):
                    if len(raw) > MAX_MESSAGE or not raw.endswith(b'\n'):
                        break
                    request = json.loads(raw)
                    method, args = request['method'], request['args']
                    if not isinstance(args, list):
                        raise ValueError('invalid host arguments')
                    if method == 'observe' and session is None and not args:
                        self._reply(self.server.observe())
                        break
                    if method == 'begin' and session is None and not args:
                        if not self.server.lock.acquire(timeout=5):
                            raise TimeoutError('frontend operation is already locked')
                        operation.callback(self.server.lock.release)
                        operation.enter_context(self.server.host.operation())
                        session = _Session(self.server)
                        self._reply(True)
                    elif method == 'end' and session is not None and not args:
                        operation.close()
                        self._reply(True)
                        break
                    elif session is not None:
                        self._reply(session.dispatch(method, args))
                    else:
                        raise PermissionError('host operation lock is required')
            except Exception:
                try:
                    self.wfile.write(b'{"ok":false}\n')
                except OSError:
                    pass

    def _reply(self, result):
        if isinstance(result, (Baseline, Candidate)):
            result = asdict(result)
        wire = json.dumps({'ok': True, 'result': result}, separators=(',', ':')).encode('utf-8')
        if len(wire) >= MAX_MESSAGE:
            raise ValueError('host response exceeds size limit')
        self.wfile.write(wire + b'\n')


class HostService(socketserver.ThreadingUnixStreamServer):
    """The registrar supplies a scoped Host, verifier, and separate private ledger."""

    daemon_threads = True

    def __init__(self, path: Path, host, verify_approval, ledger: Path):
        self.path = Path(path)
        self.host = host
        self.verify_approval = verify_approval
        self.ledger = Path(ledger)
        self.lock = Lock()
        self._socket_identity = None
        for directory in (self.path.parent, self.ledger.parent):
            info = directory.lstat()
            if (not directory.is_absolute() or not stat.S_ISDIR(info.st_mode)
                    or info.st_uid != os.geteuid() or info.st_mode & 0o077):
                raise PermissionError('host service requires private owner-controlled directories')
        fd = os.open(self.ledger, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_mode & 0o077 or info.st_nlink != 1):
                raise PermissionError('host approval ledger must be private')
        finally:
            os.close(fd)
        with closing(sqlite3.connect(self.ledger, timeout=5)) as db, db:
            db.execute(
                'CREATE TABLE IF NOT EXISTS frontend_host_operations '
                '(operation_id TEXT PRIMARY KEY, forward_digest TEXT NOT NULL)'
            )
        super().__init__(str(self.path), _Connection)
        info = self.path.lstat()
        self._socket_identity = info.st_dev, info.st_ino
        try:
            self.path.chmod(0o600)
        except Exception:
            self.server_close()
            raise

    def observe(self):
        with self.lock:
            return self.host.observe()

    def record(self, operation_id, digest):
        with closing(sqlite3.connect(self.ledger, timeout=5)) as db, db:
            db.execute('INSERT INTO frontend_host_operations VALUES (?, ?)', (operation_id, digest))

    def recorded(self, operation_id, digest):
        with closing(sqlite3.connect(self.ledger, timeout=5)) as db:
            return db.execute(
                'SELECT forward_digest FROM frontend_host_operations WHERE operation_id = ?', (operation_id,),
            ).fetchone() == (digest,)

    def server_close(self):
        super().server_close()
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return
        if self._socket_identity == (info.st_dev, info.st_ino) and stat.S_ISSOCK(info.st_mode):
            self.path.unlink()
