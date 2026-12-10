"""Verify administrator-issued Ed25519 approvals on the trusted host.

Sign the exact bytes SIGNATURE_DOMAIN + UTF-8 JSON. Place that JSON and its
raw 64-byte detached signature in the protected inbox as <grant-id>.json and
<grant-id>.sig. The host is provisioned with the issuer's public SPKI DER key.
The issuer keeps the private key outside this process.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import TemporaryDirectory

from frontend_replacement import Plan, RestorePlan, VerifiedApproval


SIGNATURE_DOMAIN = b'luohao-blog/frontend-replacement-approval/v1\n'
PUBLIC_KEY_PREFIX = bytes.fromhex('302a300506032b6570032100')
CLAIM_FIELDS = {'grant_id', 'plan_digest', 'environment', 'target', 'issued_at', 'expires_at'}
MAX_APPROVAL_LIFETIME = timedelta(minutes=5)
MAX_CLAIM_BYTES = 4096


@contextmanager
def _trusted_directory(path: Path, owner_uid: int):
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('approval directories require absolute normalized paths')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open('/', flags)
    try:
        for part in path.parts[1:]:
            next_directory = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = next_directory
            metadata = os.fstat(directory)
            if (metadata.st_uid not in {0, owner_uid}
                    or (metadata.st_mode & 0o022
                        and not (metadata.st_uid == 0 and metadata.st_mode & stat.S_ISVTX))):
                raise ValueError('approval path has an untrusted ancestor')
        metadata = os.fstat(directory)
        if metadata.st_uid != owner_uid or metadata.st_mode & 0o022:
            raise ValueError('approval directory must be protected by its configured owner')
        yield directory
    finally:
        os.close(directory)


def _read_regular(directory: int, name: str, owner_uid: int, limit: int) -> bytes:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    descriptor = os.open(name, flags, dir_fd=directory)
    with os.fdopen(descriptor, 'rb') as source:
        metadata = os.fstat(source.fileno())
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != owner_uid
                or metadata.st_mode & 0o022 or metadata.st_size > limit):
            raise ValueError('approval input must be a bounded owner-controlled regular file')
        data = source.read(limit + 1)
        if len(data) > limit:
            raise ValueError('approval input exceeds its size limit')
        return data


def _unique_object(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError('approval contains duplicate fields')
    return values


def _utc_instant(value: str) -> datetime:
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z', value):
        raise ValueError('approval times must use UTC with second precision')
    return datetime.fromisoformat(value[:-1] + '+00:00')


class ApprovalVerifier:
    """Check bounded detached signatures against one provisioned issuer key."""

    def __init__(
        self, inbox: Path, public_key: Path, *, owner_uid: int = 0,
        openssl: Path = Path('/usr/bin/openssl'),
    ):
        self._inbox = Path(inbox)
        self._owner_uid = owner_uid
        self._openssl = Path(openssl)
        if not self._openssl.is_absolute():
            raise ValueError('OpenSSL requires a fixed absolute executable path')
        key = Path(public_key)
        with _trusted_directory(key.parent, owner_uid) as directory:
            self._public_key = _read_regular(directory, key.name, owner_uid, 44)
        if len(self._public_key) != 44 or not self._public_key.startswith(PUBLIC_KEY_PREFIX):
            raise ValueError('issuer public key must be Ed25519 SPKI DER')

    def __call__(self, grant_id: str, plan: Plan | RestorePlan) -> VerifiedApproval | None:
        if not isinstance(grant_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', grant_id):
            return None
        if not isinstance(plan, (Plan, RestorePlan)):
            return None
        try:
            with _trusted_directory(self._inbox, self._owner_uid) as directory:
                payload = _read_regular(directory, f'{grant_id}.json', self._owner_uid, MAX_CLAIM_BYTES)
                signature = _read_regular(directory, f'{grant_id}.sig', self._owner_uid, 64)
            if len(signature) != 64:
                return None
            claims = json.loads(payload.decode('utf-8'), object_pairs_hook=_unique_object)
            if (not isinstance(claims, dict) or set(claims) != CLAIM_FIELDS
                    or not all(isinstance(value, str) for value in claims.values())
                    or claims['grant_id'] != grant_id or claims['plan_digest'] != plan.digest
                    or claims['environment'] != plan.baseline.environment
                    or claims['target'] != plan.baseline.target):
                return None
            issued_at = _utc_instant(claims['issued_at'])
            expires_at = _utc_instant(claims['expires_at'])
            if (not issued_at <= datetime.now(timezone.utc) < expires_at
                    or expires_at - issued_at > MAX_APPROVAL_LIFETIME):
                return None
            if not self._verify_signature(payload, signature) or expires_at <= datetime.now(timezone.utc):
                return None
            return VerifiedApproval(grant_id, plan.digest, plan.baseline.environment,
                                    plan.baseline.target, expires_at)
        except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
            return None

    def _verify_signature(self, payload: bytes, signature: bytes) -> bool:
        with TemporaryDirectory(prefix='blog-approval-', dir='/tmp') as workspace:
            root = Path(workspace)
            message = root / 'claims'
            message.write_bytes(SIGNATURE_DOMAIN + payload)
            public_key = root / 'issuer.der'
            public_key.write_bytes(self._public_key)
            signature_file = root / 'claims.sig'
            signature_file.write_bytes(signature)
            process = subprocess.run(
                [str(self._openssl), 'pkeyutl', '-verify', '-rawin', '-pubin',
                 '-keyform', 'DER', '-inkey', str(public_key), '-in', str(message),
                 '-sigfile', str(signature_file)],
                cwd='/', env={'PATH': '/usr/bin:/bin', 'OPENSSL_CONF': '/dev/null'},
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=5, check=False,
            )
            return process.returncode == 0
