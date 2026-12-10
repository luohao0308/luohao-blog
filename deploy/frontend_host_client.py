"""Connect the frontend command to a separately registered local execution host."""

from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
import json
import os
from pathlib import Path
import socket
import stat

from frontend_replacement import Baseline, Candidate, Plan, RestorePlan, VerifiedApproval


MAX_MESSAGE = 64 * 1024


class HostClient:
    """Fixed, bounded requests over the host's owner-controlled Unix socket."""

    def __init__(self, socket_path: Path):
        self._path = Path(socket_path)
        self._stream = None

    @contextmanager
    def _connect(self):
        parent = self._path.parent.lstat()
        endpoint = self._path.lstat()
        uid = os.geteuid()
        if (not self._path.is_absolute()
                or not stat.S_ISDIR(parent.st_mode) or parent.st_uid != uid or parent.st_mode & 0o022
                or not stat.S_ISSOCK(endpoint.st_mode) or endpoint.st_uid != uid or endpoint.st_mode & 0o022):
            raise ValueError('host socket must be owned and protected by the deployment user')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(180)
            connection.connect(str(self._path))
            with connection.makefile('rwb') as stream:
                yield stream

    @staticmethod
    def _exchange(stream, method, args):
        request = json.dumps({'method': method, 'args': args}, separators=(',', ':')).encode('utf-8')
        if len(request) >= MAX_MESSAGE:
            raise ValueError('host request exceeds size limit')
        stream.write(request + b'\n')
        stream.flush()
        raw = stream.readline(MAX_MESSAGE + 1)
        if not raw.endswith(b'\n') or len(raw) > MAX_MESSAGE:
            raise RuntimeError('host response incomplete or exceeds size limit')
        response = json.loads(raw)
        if (not isinstance(response, dict) or response.get('ok') is not True
                or set(response) != {'ok', 'result'}):
            raise RuntimeError('host did not confirm the request')
        return response['result']

    def _call(self, method, *args):
        if self._stream is not None:
            return self._exchange(self._stream, method, args)
        with self._connect() as stream:
            return self._exchange(stream, method, args)

    def _locked_call(self, method, *args):
        if self._stream is None:
            raise RuntimeError('host operation lock is required')
        return self._call(method, *args)

    @contextmanager
    def operation(self):
        if self._stream is not None:
            raise RuntimeError('nested host operation')
        with self._connect() as stream:
            if self._exchange(stream, 'begin', ()) is not True:
                raise RuntimeError('host operation lock could not be confirmed')
            self._stream = stream
            try:
                yield
            except BaseException:
                # End the session by closing the connection. In-flight requests
                # remain the host's responsibility until settled or fenced.
                raise
            else:
                if self._exchange(stream, 'end', ()) is not True:
                    raise RuntimeError('host operation lock release could not be confirmed')
            finally:
                self._stream = None

    def observe(self) -> Baseline:
        return Baseline(**self._call('observe'))

    def unrelated_fingerprint(self) -> str:
        return self._locked_call('unrelated_fingerprint')

    def settle(self, operation_id: str) -> bool:
        return self._locked_call('settle', operation_id)

    def find_candidate(self, baseline: Baseline, operation_id: str) -> Candidate | None:
        result = self._locked_call('find_candidate', asdict(baseline), operation_id)
        return Candidate(**result) if result is not None else None

    def create_candidate(self, baseline: Baseline, operation_id: str) -> Candidate:
        return Candidate(**self._locked_call('create_candidate', asdict(baseline), operation_id))

    def healthy(self, candidate: Candidate, timeout: int) -> bool:
        return self._locked_call('healthy', asdict(candidate), timeout)

    def current_route(self, route_id: str) -> str:
        return self._locked_call('current_route', route_id)

    def confirmed_stopped(self, route_id: str, candidate: Candidate) -> bool:
        return self._locked_call('confirmed_stopped', route_id, asdict(candidate))

    def replace_route(
        self, route_id: str, expected_dial: str, destination: Candidate, operation_id: str,
    ) -> bool:
        return self._locked_call('replace_route', route_id, expected_dial, asdict(destination), operation_id)

    def smoke(self, expected_dial: str, timeout: int) -> bool | None:
        return self._locked_call('smoke', expected_dial, timeout)

    def verify_approval(self, grant_id: str, plan: Plan | RestorePlan) -> VerifiedApproval | None:
        result = self._locked_call('verify_approval', grant_id, asdict(plan))
        if result is None:
            return None
        expiry = datetime.fromisoformat(result['expires_at'].replace('Z', '+00:00'))
        approval = VerifiedApproval(**{**result, 'expires_at': expiry})
        if approval.grant_id != grant_id:
            raise ValueError('host returned approval for another grant')
        return approval
