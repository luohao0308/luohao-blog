"""Generate ephemeral issuer keys and test the real detached signature verifier."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from frontend_approval import ApprovalVerifier, SIGNATURE_DOMAIN
from frontend_replacement import Baseline, Candidate, Plan, RestorePlan


PLAN = Plan(Baseline('staging', 'frontend', 'old', 'sha256:' + 'a' * 64,
                     'caddy', 'old:3000', 'b' * 64, 'c' * 64))
RESTORE = RestorePlan(PLAN, Candidate('new', PLAN.baseline.image_id, 'new:3000', 'b' * 64), 'd' * 32)


@unittest.skipUnless(shutil.which('openssl'), 'requires OpenSSL with Ed25519 support')
class ApprovalVerifierTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix='blog-approval-test-', dir='/tmp')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.inbox = self.root / 'inbox'
        self.inbox.mkdir(mode=0o700)
        self.openssl = Path(shutil.which('openssl')).resolve()
        self.private_key = self.root / 'private.pem'
        self.public_key = self.root / 'public.der'
        self.run_openssl('genpkey', '-algorithm', 'ED25519', '-out', self.private_key)
        self.run_openssl('pkey', '-in', self.private_key, '-pubout', '-outform', 'DER', '-out', self.public_key)
        self.verifier = ApprovalVerifier(
            self.inbox, self.public_key, owner_uid=os.geteuid(), openssl=self.openssl,
        )

    def run_openssl(self, *args):
        subprocess.run([self.openssl, *args], check=True, capture_output=True, timeout=5)

    def claims(self, plan=PLAN, grant_id='approved-plan'):
        now = datetime.now(timezone.utc)
        return dict(
            grant_id=grant_id, plan_digest=plan.digest, environment=plan.baseline.environment,
            target=plan.baseline.target, issued_at=self.utc(now - timedelta(seconds=1)),
            expires_at=self.utc(now + timedelta(minutes=2)),
        )

    @staticmethod
    def utc(value):
        return value.strftime('%Y-%m-%dT%H:%M:%SZ')

    def issue(self, claims, *, payload=None, domain=SIGNATURE_DOMAIN, sign_with=None):
        grant_id = claims['grant_id']
        payload = json.dumps(claims).encode() if payload is None else payload
        message = self.root / 'message'
        message.write_bytes(domain + payload)
        (self.inbox / f'{grant_id}.json').write_bytes(payload)
        self.run_openssl('pkeyutl', '-sign', '-rawin', '-inkey', sign_with or self.private_key,
                         '-in', message, '-out', self.inbox / f'{grant_id}.sig')

    def test_verifies_exact_replacement_and_independent_restore(self):
        for plan, grant_id in ((PLAN, 'approved-plan'), (RESTORE, 'approved-restore')):
            with self.subTest(grant_id=grant_id):
                claims = self.claims(plan, grant_id)
                self.issue(claims)
                result = self.verifier(grant_id, plan)
                self.assertIsNotNone(result)
                self.assertEqual(result.grant_id, grant_id)
                self.assertEqual(result.plan_digest, plan.digest)
                self.assertEqual(result.environment, plan.baseline.environment)
                self.assertEqual(result.target, plan.baseline.target)
                self.assertEqual(result.expires_at.isoformat(), claims['expires_at'].replace('Z', '+00:00'))
        self.assertIsNone(self.verifier('approved-plan', RESTORE))
        self.assertIsNone(self.verifier('approved-restore', PLAN))
        self.assertIsNone(self.verifier('approved-restore', replace(RESTORE, operation_id='e' * 32)))

    def test_rejects_tampered_different_domain_and_wrong_signing_key(self):
        claims = self.claims()
        self.issue(claims)
        payload = self.inbox / 'approved-plan.json'
        payload.write_bytes(payload.read_bytes() + b'\n')
        self.assertIsNone(self.verifier('approved-plan', PLAN))
        self.issue(claims, domain=b'other-project\n')
        self.assertIsNone(self.verifier('approved-plan', PLAN))
        different_key = self.root / 'different.pem'
        self.run_openssl('genpkey', '-algorithm', 'ED25519', '-out', different_key)
        self.issue(claims, sign_with=different_key)
        self.assertIsNone(self.verifier('approved-plan', PLAN))

    def test_rejects_scope_and_time_mismatches_even_with_valid_signature(self):
        now = datetime.now(timezone.utc)
        for overrides in (
            {'plan_digest': 'e' * 64},
            {'environment': 'production'},
            {'target': 'backend'},
            {'expires_at': self.utc(now - timedelta(seconds=1))},
            {'issued_at': self.utc(now + timedelta(seconds=15))},
            {'issued_at': self.utc(now - timedelta(minutes=6))},
            {'expires_at': self.utc(now + timedelta(minutes=6))},
        ):
            with self.subTest(overrides=overrides):
                self.issue({**self.claims(), **overrides})
                self.assertIsNone(self.verifier('approved-plan', PLAN))
        self.assertIsNone(self.verifier('../approved-plan', PLAN))

    def test_rejects_duplicate_claims_unsafe_file_and_linked_key(self):
        claims = self.claims()
        duplicated = b'{"target":"frontend",' + json.dumps(claims).encode()[1:]
        self.issue(claims, payload=duplicated)
        self.assertIsNone(self.verifier('approved-plan', PLAN))
        self.issue(claims)
        payload = self.inbox / 'approved-plan.json'
        payload.chmod(0o666)
        self.assertIsNone(self.verifier('approved-plan', PLAN))
        archived = self.root / 'archived.json'
        payload.chmod(0o600)
        payload.rename(archived)
        payload.symlink_to(archived)
        self.assertIsNone(self.verifier('approved-plan', PLAN))
        linked_key = self.root / 'linked.der'
        linked_key.symlink_to(self.public_key)
        with self.assertRaises(OSError):
            ApprovalVerifier(self.inbox, linked_key, owner_uid=os.geteuid(), openssl=self.openssl)

    def test_rejects_oversized_claim_and_wrong_public_key_format(self):
        claims = self.claims()
        self.issue(claims, payload=json.dumps(claims).encode() + b' ' * 4096)
        self.assertIsNone(self.verifier('approved-plan', PLAN))
        invalid_key = self.root / 'invalid.der'
        invalid_key.write_bytes(b'x' * 44)
        with self.assertRaisesRegex(ValueError, 'Ed25519'):
            ApprovalVerifier(self.inbox, invalid_key, owner_uid=os.geteuid(), openssl=self.openssl)
