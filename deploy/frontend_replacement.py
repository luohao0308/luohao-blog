"""Same-image frontend replacement for a trusted deployment host."""

from __future__ import annotations

from contextlib import AbstractContextManager, closing
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Callable, Protocol
from uuid import uuid4


@dataclass(frozen=True)
class Baseline:
    environment: str
    target: str
    original_id: str
    image_id: str
    route_id: str
    route_dial: str
    configuration_sha256: str
    unrelated_sha256: str


@dataclass(frozen=True)
class Candidate:
    container_id: str
    image_id: str
    route_dial: str
    configuration_sha256: str


@dataclass(frozen=True)
class Plan:
    baseline: Baseline
    health_timeout: int = 30

    @property
    def digest(self) -> str:
        body = {"kind": "frontend-same-image-replacement", "schemaVersion": 1, **asdict(self)}
        return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class RestorePlan:
    replacement: Plan
    candidate: Candidate
    operation_id: str

    @property
    def baseline(self) -> Baseline:
        return self.replacement.baseline

    @property
    def digest(self) -> str:
        body = {
            "kind": "frontend-same-image-restore",
            "schemaVersion": 1,
            "replacementDigest": self.replacement.digest,
            "operationId": self.operation_id,
            "candidate": asdict(self.candidate),
        }
        return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Result:
    status: str
    candidate: Candidate | None
    operation_id: str


@dataclass(frozen=True)
class VerifiedApproval:
    """Approval claims delivered in process by the trusted host's verifier."""

    grant_id: str
    plan_digest: str
    environment: str
    target: str
    expires_at: datetime


def consume_verified_approval(ledger: Path, approval: VerifiedApproval, plan: Plan | RestorePlan) -> bool:
    """Atomically claim verified claims in a host-owned, persistent ledger."""
    if (
        not isinstance(approval, VerifiedApproval)
        or not isinstance(approval.grant_id, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", approval.grant_id)
        or approval.plan_digest != plan.digest
        or approval.environment != plan.baseline.environment
        or approval.target != plan.baseline.target
        or not isinstance(approval.expires_at, datetime)
        or approval.expires_at.utcoffset() is None
        or approval.expires_at <= datetime.now(timezone.utc)
    ):
        return False
    with closing(sqlite3.connect(ledger, timeout=5)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS retained_frontend_approval "
            "(grant_id TEXT PRIMARY KEY, plan_digest TEXT NOT NULL)"
        )
        db.execute("BEGIN IMMEDIATE")
        if approval.expires_at <= datetime.now(timezone.utc):
            return False
        inserted = db.execute(
            "INSERT INTO retained_frontend_approval VALUES (?, ?) ON CONFLICT(grant_id) DO NOTHING",
            (approval.grant_id, plan.digest),
        )
        return inserted.rowcount == 1


class ReplacementError(RuntimeError):
    def __init__(self, phase: str, message: str):
        self.phase = phase
        self.operation_id: str | None = None
        super().__init__(f"{phase}: {message}")


class Host(Protocol):
    """Host-scoped capabilities, supplied by the trusted execution environment.

    observe() binds the active route, live original, normalized configuration
    and inventory of unrelated services. healthy() verifies the supplied exact
    container, image and configuration. smoke() checks traffic and proves the
    expected route. A False probe result means a verified failure.
    confirmed_stopped() independently proves that the pinned route still
    points to the exact candidate and that it has exited. replace_route()
    reads the route revision, verifies the destination's exact identity and
    readiness immediately before the write, then compares the route revision
    atomically. current_route() reads the pinned route on the same host.

    Mutations are keyed by operation ID. Create uses a stable candidate identity
    discoverable by find_candidate(), which returns None only when absence is
    proven. settle() returns True only when all prior writes for that ID can no
    longer take effect. A route read or transport timeout alone cannot prove it.
    The host must provide that guarantee across restart, under its scope lock.
    """

    def operation(self) -> AbstractContextManager: ...
    def observe(self) -> Baseline: ...
    def unrelated_fingerprint(self) -> str: ...
    def settle(self, operation_id: str) -> bool: ...
    def find_candidate(self, baseline: Baseline, operation_id: str) -> Candidate | None: ...
    def create_candidate(self, baseline: Baseline, operation_id: str) -> Candidate: ...
    def healthy(self, candidate: Candidate, timeout: int) -> bool: ...
    def current_route(self, route_id: str) -> str: ...
    def confirmed_stopped(self, route_id: str, candidate: Candidate) -> bool: ...
    def replace_route(
        self, route_id: str, expected_dial: str, destination: Candidate, operation_id: str,
    ) -> bool: ...
    def smoke(self, expected_dial: str, timeout: int) -> bool | None: ...


def _validate_plan(plan: Plan) -> None:
    baseline = plan.baseline
    if not isinstance(baseline, Baseline) or baseline.target != "frontend":
        raise ReplacementError("preflight", "expected the frontend target")
    for value in (baseline.environment, baseline.original_id, baseline.route_id, baseline.route_dial):
        if not isinstance(value, str) or not value.strip():
            raise ReplacementError("preflight", "baseline identity is incomplete")
    for value, pattern in (
        (baseline.image_id, "sha256:[0-9a-f]{64}"),
        (baseline.configuration_sha256, "[0-9a-f]{64}"),
        (baseline.unrelated_sha256, "[0-9a-f]{64}"),
    ):
        if not isinstance(value, str) or not re.fullmatch(pattern, value):
            raise ReplacementError("preflight", "baseline requires immutable image and configuration identities")
    if type(plan.health_timeout) is not int or not 1 <= plan.health_timeout <= 120:
        raise ReplacementError("preflight", "health timeout must be between 1 and 120 seconds")


def prepare(host: Host, *, health_timeout: int = 30) -> Plan:
    """Collect only the current frontend baseline and build a digest-bound plan."""
    try:
        plan = Plan(host.observe(), health_timeout)
    except Exception as exc:
        raise ReplacementError("preflight", "could not read the baseline") from exc
    _validate_plan(plan)
    return plan


def _unchanged(host: Host, baseline: Baseline, phase: str) -> None:
    if host.unrelated_fingerprint() != baseline.unrelated_sha256:
        raise ReplacementError(phase, "unrelated service inventory changed")


def _open_journal(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=5)
    try:
        db.execute(
            "CREATE TABLE IF NOT EXISTS frontend_replacement_journal ("
            "operation_id TEXT PRIMARY KEY, environment TEXT NOT NULL, target TEXT NOT NULL, "
            "payload TEXT NOT NULL, outcome TEXT)"
        )
        db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS frontend_replacement_pending "
            "ON frontend_replacement_journal(environment, target) WHERE outcome IS NULL"
        )
        return db
    except Exception:
        db.close()
        raise


def _pending(path: Path, baseline: Baseline) -> str | None:
    with closing(_open_journal(path)) as db:
        row = db.execute(
            "SELECT operation_id FROM frontend_replacement_journal "
            "WHERE environment = ? AND target = ? AND outcome IS NULL",
            (baseline.environment, baseline.target),
        ).fetchone()
        return row[0] if row else None


def _record(path: Path, plan: Plan, operation_id: str) -> None:
    payload = {"replacement": asdict(plan), "candidate": None, "operation_id": operation_id}
    with closing(_open_journal(path)) as db, db:
        db.execute(
            "INSERT INTO frontend_replacement_journal VALUES (?, ?, ?, ?, NULL)",
            (operation_id, plan.baseline.environment, plan.baseline.target,
             json.dumps(payload, sort_keys=True)),
        )


def _bind_candidate(path: Path, operation: RestorePlan) -> None:
    with closing(_open_journal(path)) as db, db:
        cursor = db.execute(
            "UPDATE frontend_replacement_journal SET payload = ? "
            "WHERE operation_id = ? AND outcome IS NULL",
            (json.dumps(asdict(operation), sort_keys=True), operation.operation_id),
        )
        if cursor.rowcount != 1:
            raise ReplacementError("journal", "operation is no longer pending")


def _finish(
    path: Path, operation_id: str, outcome: str, candidate: Candidate | None,
    *, discovered: RestorePlan | None = None,
) -> Result:
    payload = json.dumps(asdict(discovered), sort_keys=True) if discovered is not None else None
    with closing(_open_journal(path)) as db, db:
        cursor = db.execute(
            "UPDATE frontend_replacement_journal SET outcome = ?, payload = COALESCE(?, payload) "
            "WHERE operation_id = ? AND outcome IS NULL",
            (outcome, payload, operation_id),
        )
        if cursor.rowcount != 1:
            raise ReplacementError("journal", "operation is no longer pending")
    return Result(outcome, candidate, operation_id)


def _validate_candidate(candidate: Candidate, baseline: Baseline, phase: str) -> None:
    if (
        not isinstance(candidate, Candidate)
        or not isinstance(candidate.container_id, str)
        or not candidate.container_id.strip()
        or candidate.container_id == baseline.original_id
        or not isinstance(candidate.route_dial, str)
        or not candidate.route_dial.strip()
        or candidate.route_dial == baseline.route_dial
        or candidate.image_id != baseline.image_id
        or candidate.configuration_sha256 != baseline.configuration_sha256
    ):
        raise ReplacementError(phase, "candidate differs from the approved image or configuration")


def _original(baseline: Baseline) -> Candidate:
    return Candidate(baseline.original_id, baseline.image_id, baseline.route_dial,
                     baseline.configuration_sha256)


def _candidate_readiness(
    host: Host, baseline: Baseline, candidate: Candidate, timeout: int,
) -> bool | None:
    try:
        readiness = host.smoke(candidate.route_dial, timeout)
    except Exception:
        if host.confirmed_stopped(baseline.route_id, candidate) is True:
            return False
        raise
    if readiness is True or readiness is False:
        return readiness
    if host.confirmed_stopped(baseline.route_id, candidate) is True:
        return False
    return None


def _restore(
    host: Host,
    operation: RestorePlan,
    consume: Callable[[RestorePlan], bool] | None,
    journal: Path,
) -> Result:
    baseline = operation.baseline
    original = _original(baseline)
    timeout = operation.replacement.health_timeout
    target = host.current_route(baseline.route_id)
    _unchanged(host, baseline, "restore")
    if target == original.route_dial:
        return _verify_original(host, operation.replacement, operation.operation_id, operation.candidate, journal)
    if target != operation.candidate.route_dial:
        raise ReplacementError("restore", "active route differs from the recorded candidate")
    readiness = _candidate_readiness(host, baseline, operation.candidate, timeout)
    if readiness is True:
        if host.healthy(operation.candidate, timeout) is not True:
            raise ReplacementError("restore", "active candidate identity or health could not be verified")
        _unchanged(host, baseline, "smoke")
        return _finish(journal, operation.operation_id, "switched", operation.candidate)
    if readiness is not False:
        raise ReplacementError("restore", "candidate failure is not confirmed")
    if host.healthy(original, timeout) is not True:
        raise ReplacementError("restore", "original frontend is not ready to receive traffic")
    _unchanged(host, baseline, "restore")
    if consume is None or consume(operation) is not True:
        raise ReplacementError("restore-approval", "restore approval was not verified and consumed")
    _unchanged(host, baseline, "restore")
    if host.replace_route(baseline.route_id, target, original, operation.operation_id) is not True:
        raise ReplacementError("restore", "original route restoration was not confirmed")
    if host.smoke(original.route_dial, timeout) is not True:
        raise ReplacementError("restore-smoke", "restored frontend did not pass smoke checks")
    _unchanged(host, baseline, "restore-smoke")
    return _finish(journal, operation.operation_id, "restored-original", operation.candidate)


def _verify_original(
    host: Host, plan: Plan, operation_id: str, candidate: Candidate | None, journal: Path,
    *, discovered: RestorePlan | None = None,
) -> Result:
    baseline = plan.baseline
    if (host.current_route(baseline.route_id) != baseline.route_dial
            or host.healthy(_original(baseline), plan.health_timeout) is not True
            or host.smoke(baseline.route_dial, plan.health_timeout) is not True):
        raise ReplacementError("restore-smoke", "original route is not verified healthy")
    _unchanged(host, baseline, "restore-smoke")
    return _finish(journal, operation_id, "original-verified", candidate, discovered=discovered)


def restore(
    host: Host,
    operation_id: str,
    consume_approval: Callable[[RestorePlan], bool],
    *,
    journal: Path,
) -> Result:
    """Settle prior requests, then verify or restore the route under the host lock."""
    try:
        with host.operation():
            with closing(_open_journal(journal)) as db:
                row = db.execute(
                    "SELECT payload FROM frontend_replacement_journal "
                    "WHERE operation_id = ? AND outcome IS NULL", (operation_id,),
                ).fetchone()
            if row is None:
                raise ReplacementError("journal", "pending operation not found")
            data = json.loads(row[0])
            plan = Plan(Baseline(**data["replacement"]["baseline"]), data["replacement"]["health_timeout"])
            _validate_plan(plan)
            if host.settle(operation_id) is not True:
                raise ReplacementError("settle", "an earlier host request may still take effect")
            if data["candidate"] is None:
                candidate = host.find_candidate(plan.baseline, operation_id)
                discovered = None
                if candidate is not None:
                    _validate_candidate(candidate, plan.baseline, "restore")
                    discovered = RestorePlan(plan, candidate, operation_id)
                return _verify_original(host, plan, operation_id, candidate, journal, discovered=discovered)
            operation = RestorePlan(plan, Candidate(**data["candidate"]), operation_id)
            _validate_candidate(operation.candidate, plan.baseline, "restore")
            return _restore(host, operation, consume_approval, journal)
    except ReplacementError as exc:
        exc.operation_id = operation_id
        raise
    except Exception as exc:
        error = ReplacementError("restore", "host operation could not be confirmed")
        error.operation_id = operation_id
        raise error from exc


def execute(
    host: Host,
    plan: Plan,
    consume_approval: Callable[[Plan], bool],
    *,
    journal: Path,
    consume_restore_approval: Callable[[RestorePlan], bool] | None = None,
) -> Result:
    """Run the approved operation under the host lock and record before creating the candidate."""
    _validate_plan(plan)
    baseline = plan.baseline
    timeout = plan.health_timeout
    phase = "lock"
    operation_id = None
    try:
        with host.operation():
            phase = "journal"
            operation_id = _pending(journal, baseline)
            if operation_id is not None:
                raise ReplacementError(phase, "a previous route operation needs reconciliation")
            phase = "preflight"
            if host.observe() != baseline:
                raise ReplacementError(phase, "approved baseline is no longer current")
            phase = "approval"
            if consume_approval(plan) is not True:
                raise ReplacementError(phase, "approval was not verified and consumed")

            phase = "create"
            if host.observe() != baseline:
                raise ReplacementError(phase, "baseline changed before candidate creation")
            phase = "journal"
            operation_id = uuid4().hex
            _record(journal, plan, operation_id)
            phase = "create"
            candidate = host.create_candidate(baseline, operation_id)
            _validate_candidate(candidate, baseline, phase)
            operation = RestorePlan(plan, candidate, operation_id)
            phase = "journal"
            _bind_candidate(journal, operation)

            phase = "candidate-health"
            if host.healthy(candidate, timeout) is not True:
                raise ReplacementError(phase, "candidate did not pass readiness checks")
            phase = "switch"
            if host.observe() != baseline:
                raise ReplacementError(phase, "baseline changed before the route switch")
            _unchanged(host, baseline, phase)
            if host.replace_route(baseline.route_id, baseline.route_dial, candidate, operation_id) is not True:
                raise ReplacementError(phase, "candidate route change was not confirmed")

            phase = "smoke"
            ready = _candidate_readiness(host, baseline, candidate, timeout)
            _unchanged(host, baseline, phase)
            if ready is True:
                phase = "journal"
                result = _finish(journal, operation.operation_id, "switched", operation.candidate)
            elif ready is False:
                phase = "restore"
                result = _restore(host, operation, consume_restore_approval, journal)
            else:
                raise ReplacementError(phase, "candidate smoke result is unknown")
            phase = "unlock"
        return result
    except ReplacementError as exc:
        exc.operation_id = operation_id
        raise
    except Exception as exc:
        error = ReplacementError(phase, "host operation could not be confirmed")
        error.operation_id = operation_id
        raise error from exc
