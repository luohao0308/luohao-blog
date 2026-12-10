"""Host-side entry point for a plan-bound frontend replacement."""

from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

import frontend_replacement as replacement


HOST_SOCKET = Path("/run/luohao-blog/frontend-replacement.sock")
STATE_DIRECTORY = Path("/var/lib/luohao-blog/frontend-replacement")
PLAN_ID = re.compile(r"[0-9a-f]{64}")
OPERATION_ID = re.compile(r"[0-9a-f]{32}")
GRANT_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        raise replacement.ReplacementError("arguments", "invalid replacement command arguments")


def _identifier(pattern):
    def parse(value):
        if not pattern.fullmatch(value):
            raise argparse.ArgumentTypeError("invalid identifier")
        return value

    return parse


def _arguments(argv):
    parser = _Parser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("preflight")
    review = commands.add_parser("review")
    identity = review.add_mutually_exclusive_group(required=True)
    identity.add_argument("--plan-id", type=_identifier(PLAN_ID))
    identity.add_argument("--operation-id", type=_identifier(OPERATION_ID))
    execute = commands.add_parser("execute")
    execute.add_argument("--plan-id", required=True, type=_identifier(PLAN_ID))
    execute.add_argument("--grant-id", required=True, type=_identifier(GRANT_ID))
    execute.add_argument("--restore-grant-id", type=_identifier(GRANT_ID))
    restore = commands.add_parser("restore")
    restore.add_argument("--operation-id", required=True, type=_identifier(OPERATION_ID))
    restore.add_argument("--grant-id", required=True, type=_identifier(GRANT_ID))
    args = parser.parse_args(argv)
    if args.command == "execute" and args.grant_id == args.restore_grant_id:
        parser.error("execution and restoration require distinct grants")
    return args


def _state_path(directory: Path | None) -> Path:
    owner = os.geteuid()
    if directory is None:
        if owner != 0:
            raise PermissionError("replacement state requires a root-owned host")
        directory = STATE_DIRECTORY
        for parent in directory.parents:
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise PermissionError("replacement state has an untrusted parent")
    directory = Path(directory)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o077:
        raise PermissionError("replacement state requires a private, owner-controlled directory")

    ledger = directory / "state.sqlite3"
    try:
        descriptor = os.open(ledger, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(descriptor)
    info = ledger.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner
            or info.st_nlink != 1 or info.st_mode & 0o077):
        raise PermissionError("replacement state database must be a private, unlinked regular file")
    return ledger


def _save_plan(ledger: Path, plan: replacement.Plan) -> None:
    payload = json.dumps(asdict(plan), sort_keys=True, separators=(",", ":"))
    with closing(sqlite3.connect(ledger, timeout=5)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS frontend_replacement_plans "
            "(digest TEXT PRIMARY KEY, payload TEXT NOT NULL)"
        )
        db.execute(
            "INSERT INTO frontend_replacement_plans VALUES (?, ?) ON CONFLICT(digest) DO NOTHING",
            (plan.digest, payload),
        )
        stored = db.execute(
            "SELECT payload FROM frontend_replacement_plans WHERE digest = ?", (plan.digest,),
        ).fetchone()
        if stored != (payload,):
            raise ValueError("stored frontend plan disagrees with its digest")


def _load_plan(ledger: Path, digest: str) -> replacement.Plan:
    with closing(sqlite3.connect(ledger, timeout=5)) as db:
        stored = db.execute(
            "SELECT payload FROM frontend_replacement_plans WHERE digest = ?", (digest,),
        ).fetchone()
    if stored is None or not isinstance(stored[0], str) or len(stored[0]) > 8192:
        raise ValueError("invalid or missing replacement plan")
    payload = json.loads(stored[0])
    if not isinstance(payload, dict) or set(payload) != {"baseline", "health_timeout"}:
        raise ValueError("invalid stored replacement plan")
    plan = replacement.Plan(replacement.Baseline(**payload["baseline"]), payload["health_timeout"])
    if plan.digest != digest:
        raise ValueError("stored replacement plan digest mismatch")
    return plan


def _review(ledger, args):
    if args.plan_id:
        plan = _load_plan(ledger, args.plan_id)
        return {"status": "review", "operation": "replace", "planId": plan.digest,
                "environment": plan.baseline.environment, "target": plan.baseline.target,
                "original": plan.baseline.original_id, "imageId": plan.baseline.image_id}
    with closing(sqlite3.connect(ledger, timeout=5)) as db:
        row = db.execute(
            "SELECT payload FROM frontend_replacement_journal WHERE operation_id = ? AND outcome IS NULL",
            (args.operation_id,),
        ).fetchone()
    if row is None:
        raise ValueError("pending operation not found")
    body = json.loads(row[0])
    plan = replacement.Plan(replacement.Baseline(**body["replacement"]["baseline"]),
                            body["replacement"]["health_timeout"])
    candidate = replacement.Candidate(**body["candidate"])
    restore = replacement.RestorePlan(plan, candidate, args.operation_id)
    return {"status": "review", "operation": "restore", "operationId": args.operation_id,
            "planId": restore.digest, "environment": restore.baseline.environment,
            "target": restore.baseline.target, "imageId": restore.baseline.image_id,
            "original": restore.baseline.original_id, "candidate": candidate.container_id}


def _approval(host, ledger, grant_id):
    def verify(plan):
        approval = host.verify_approval(grant_id, plan)
        return (
            isinstance(approval, replacement.VerifiedApproval)
            and approval.grant_id == grant_id
            and replacement.consume_verified_approval(ledger, approval, plan)
        )

    return verify


def main(argv=None, *, host=None, state_dir=None) -> int:
    """Run on the registered host. Keyword overrides are for isolated tests."""
    phase = "arguments"
    try:
        args = _arguments(argv)
        phase = "state"
        ledger = _state_path(state_dir)
        phase = "host"
        if host is None:
            from frontend_host_client import HostClient

            host = HostClient(HOST_SOCKET)
        if args.command == "review":
            phase = "review"
            response = _review(ledger, args)
        elif args.command == "preflight":
            phase = "preflight"
            plan = replacement.prepare(host)
            phase = "plan"
            _save_plan(ledger, plan)
            response = {"status": "prepared", "planId": plan.digest}
        elif args.command == "execute":
            phase = "plan"
            plan = _load_plan(ledger, args.plan_id)
            restore_approval = (
                _approval(host, ledger, args.restore_grant_id) if args.restore_grant_id is not None else None
            )
            phase = "execute"
            result = replacement.execute(
                host, plan, _approval(host, ledger, args.grant_id),
                journal=ledger, consume_restore_approval=restore_approval,
            )
            response = {"status": result.status, "operationId": result.operation_id}
        else:
            phase = "restore"
            result = replacement.restore(
                host, args.operation_id, _approval(host, ledger, args.grant_id), journal=ledger,
            )
            response = {"status": result.status, "operationId": result.operation_id}
    except replacement.ReplacementError as exc:
        response = {"status": "blocked", "phase": exc.phase}
        if exc.operation_id is not None:
            response["operationId"] = exc.operation_id
        print(json.dumps(response))
        return 2
    except Exception:
        print(json.dumps({"status": "blocked", "phase": phase}))
        return 2

    print(json.dumps(response))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
