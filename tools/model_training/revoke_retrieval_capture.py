"""Preview or revoke one repository's shared RAG capture records locally."""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

_LIMIT = 100_000
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_SCOPE = """json_extract(sample_json, '$.provenance.source') = 'authorized-local-rag'
    AND json_extract(sample_json, '$.provenance.repository_sha256') = ?"""


def _paths(database: Path, root: Path) -> tuple[Path, str]:
    if not database.is_absolute() or not root.is_absolute():
        raise ValueError("database and repository root must be absolute")
    if database.is_symlink() or (hasattr(database, "is_junction") and database.is_junction()):
        raise ValueError("database cannot be a symlink or junction")
    database = database.resolve(strict=True)
    if not database.is_file():
        raise ValueError("database must be an existing file")
    resolved = root.resolve(strict=False)
    if os.path.normcase(str(root.absolute())) != os.path.normcase(str(resolved)):
        raise ValueError("repository root must be canonical")
    return database, hashlib.sha256(os.path.normcase(str(resolved)).encode("utf-8")).hexdigest()


def _plan(con: sqlite3.Connection, database: Path, scope: str) -> dict:
    rows = con.execute(f"SELECT record_id FROM examples WHERE {_SCOPE} ORDER BY record_id LIMIT ?",
                       (scope, _LIMIT + 1)).fetchall()
    if len(rows) > _LIMIT:
        raise ValueError("scope exceeds the bounded revocation limit")
    ids = [row[0] for row in rows]
    if any(type(value) is not str or re.fullmatch(r"[0-9a-f]{32}", value) is None for value in ids):
        raise ValueError("invalid pipeline record identity")
    active = con.execute(f"""SELECT COUNT(*) FROM teacher_queue q JOIN examples e
        ON e.record_id=q.record_id WHERE {_SCOPE} AND q.status='running'""", (scope,)).fetchone()[0]
    identity = json.dumps([str(database), scope, ids], ensure_ascii=False, separators=(",", ":"))
    return {"repository_sha256": scope, "record_count": len(ids), "running_teacher_jobs": active,
            "plan_sha256": hashlib.sha256(identity.encode("utf-8")).hexdigest()}


def revoke(database: Path, root: Path, *, confirm_plan: str | None = None) -> dict:
    """Preview by default. Confirm the exact current plan to delete in one transaction."""
    database, scope = _paths(database, root)
    if confirm_plan is not None and not _SHA.fullmatch(confirm_plan):
        raise ValueError("confirmation must be an exact SHA-256")
    mode = "ro" if confirm_plan is None else "rw"
    with closing(sqlite3.connect(database.as_uri() + "?mode=" + mode, uri=True, timeout=5)) as con:
        con.execute("BEGIN" if confirm_plan is None else "BEGIN IMMEDIATE")
        try:
            plan = _plan(con, database, scope)
            if confirm_plan is None:
                con.rollback()
                return {**plan, "deleted": 0, "mode": "preview"}
            if confirm_plan != plan["plan_sha256"]:
                raise ValueError("revocation scope changed; preview again")
            if plan["running_teacher_jobs"]:
                raise ValueError("running teacher jobs must stop before revocation")
            selected = f"SELECT record_id FROM examples WHERE {_SCOPE}"
            con.execute(f"DELETE FROM teacher_queue_events WHERE queue_id IN "
                        f"(SELECT queue_id FROM teacher_queue WHERE record_id IN ({selected}))", (scope,))
            con.execute(f"DELETE FROM teacher_queue WHERE record_id IN ({selected})", (scope,))
            con.execute(f"DELETE FROM example_events WHERE record_id IN ({selected})", (scope,))
            deleted = con.execute(f"DELETE FROM examples WHERE {_SCOPE}", (scope,)).rowcount
            con.commit()
            return {**plan, "deleted": deleted, "mode": "revoked"}
        except Exception:
            con.rollback()
            raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--confirm-plan")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(revoke(args.database, args.root, confirm_plan=args.confirm_plan), sort_keys=True))
        return 0
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
