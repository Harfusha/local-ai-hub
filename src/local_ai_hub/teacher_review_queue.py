"""Durable, blind secondary review of stored teacher proposals."""
from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import json
import sqlite3
import time
from typing import Any

from .teacher_independent_review import compare_teacher_proposals
from .training_teacher_worker import TeacherQueueWorker, _teacher_digest


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


@contextmanager
def _database(store):
    with closing(sqlite3.connect(store.path, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("""CREATE TABLE IF NOT EXISTS teacher_reviews (
            queue_id TEXT NOT NULL REFERENCES teacher_queue(queue_id) ON DELETE CASCADE,
            reviewer_model TEXT NOT NULL, reviewer_revision TEXT NOT NULL,
            primary_sha256 TEXT NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL,
            lease_expires REAL, secondary_json TEXT, receipt_json TEXT,
            PRIMARY KEY(queue_id, reviewer_model, reviewer_revision, primary_sha256)
        )""")
        with db:
            yield db


def _identity(model: str, revision: str) -> None:
    if any(type(v) is not str or not v.strip() or len(v) > 256 for v in (model, revision)):
        raise ValueError("reviewer model and revision must be explicit")


def prepare_review(store, queue_id: str, model: str, revision: str) -> dict:
    """Create or reuse a review bound to the exact stored primary proposal."""
    _identity(model, revision)
    with _database(store) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT status, proposal_json FROM teacher_queue WHERE queue_id=?", (queue_id,)).fetchone()
        if row is None:
            raise KeyError(queue_id)
        if row["status"] != "verified" or not row["proposal_json"]:
            raise ValueError("primary proposal must be verified")
        primary = json.loads(row["proposal_json"])
        primary_teacher = primary["teacher"]
        primary_digest = _teacher_digest(primary_teacher.get("revision"))
        if (primary_teacher["model"].strip().casefold() == model.strip().casefold()
                or (primary_digest is not None and primary_digest == _teacher_digest(revision))):
            raise ValueError("reviewer must be a distinct model")
        digest = _hash(primary)
        db.execute("""INSERT OR IGNORE INTO teacher_reviews
            (queue_id, reviewer_model, reviewer_revision, primary_sha256, status, revision)
            VALUES (?, ?, ?, ?, 'queued', 1)""", (queue_id, model, revision, digest))
        row = db.execute("""SELECT status, revision FROM teacher_reviews WHERE queue_id=?
            AND reviewer_model=? AND reviewer_revision=? AND primary_sha256=?""",
            (queue_id, model, revision, digest)).fetchone()
        return {"queue_id": queue_id, "model": model, "model_revision": revision,
                "primary_sha256": digest, "status": row["status"], "revision": row["revision"]}


def review_status(store, queue_id: str) -> list[dict]:
    """Return bounded metadata and receipts without disclosing proposal text."""
    from pathlib import Path

    if type(queue_id) is not str or len(queue_id) != 32 or any(c not in "0123456789abcdef" for c in queue_id):
        raise ValueError("invalid teacher queue identity")
    uri = Path(store.path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='teacher_reviews'").fetchone():
            return []
        rows = db.execute("""SELECT reviewer_model, reviewer_revision, primary_sha256,
            status, revision, receipt_json FROM teacher_reviews WHERE queue_id=?
            ORDER BY reviewer_model, reviewer_revision LIMIT 32""", (queue_id,)).fetchall()
    return [{"model": row["reviewer_model"], "model_revision": row["reviewer_revision"],
             "primary_sha256": row["primary_sha256"], "status": row["status"],
             "revision": row["revision"],
             "receipt": json.loads(row["receipt_json"]) if row["receipt_json"] else None}
            for row in rows]


def run_review(store, handle: dict, generator, *, lease_seconds: int = 300) -> dict:
    """Run only inside the reviewer model's admitted scheduler callback."""
    if type(lease_seconds) is not int or not 10 <= lease_seconds <= 3600:
        raise ValueError("invalid review lease")
    key = tuple(handle[k] for k in ("queue_id", "model", "model_revision", "primary_sha256"))
    where = "queue_id=? AND reviewer_model=? AND reviewer_revision=? AND primary_sha256=?"
    with _database(store) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM teacher_reviews WHERE " + where, key).fetchone()
        if row is None:
            raise KeyError(key[0])
        now = time.time()
        if row["status"] in ("agreement", "disagreement", "invalid"):
            return json.loads(row["receipt_json"])
        if row["status"] == "running" and row["lease_expires"] > now:
            raise ValueError("review already leased")
        primary_row = db.execute("SELECT status, proposal_json FROM teacher_queue WHERE queue_id=?", (key[0],)).fetchone()
        if primary_row is None or primary_row["status"] != "verified":
            raise ValueError("primary proposal is unavailable")
        primary = json.loads(primary_row["proposal_json"])
        if _hash(primary) != key[3]:
            raise ValueError("primary proposal changed")
        claim_revision = row["revision"] + 1
        db.execute("UPDATE teacher_reviews SET status='running', revision=?, lease_expires=? WHERE " + where,
                   (claim_revision, now + lease_seconds, *key))
    try:
        # The independent model receives the input and schema only.
        prompt = {"example_id": primary["example_id"], "input": primary["input"],
                  "proposal_schema": TeacherQueueWorker._proposal_schema(primary["task"], primary["input"]),
                  "constraints": ["Use only supplied evidence.", "Abstain when uncertain.",
                                  "Return ideal_output, label, reason, confidence and evidence."]}
        secondary = dict(generator(primary["task"], prompt))
        secondary.update({k: primary[k] for k in ("schema_version", "example_id", "task", "input", "raw_output")})
        secondary["teacher"] = {"model": key[1], "revision": key[2]}
        source = primary["input"].get("source") if primary["task"] == "preprocessing" else None
        receipt = compare_teacher_proposals(primary, secondary, source_text=source)
        try:
            secondary_json = _json(secondary)
            if len(secondary_json.encode("utf-8")) > 4_000_000:
                secondary_json = None
                receipt = {"status": "invalid", "human_approved": False, "reasons": ["response_too_large"]}
        except (ValueError, TypeError):
            secondary_json = None
            receipt = {"status": "invalid", "human_approved": False, "reasons": ["response_not_finite_json"]}
    except Exception:
        with _database(store) as db:
            db.execute("UPDATE teacher_reviews SET status='queued', revision=revision+1, lease_expires=NULL WHERE "
                       + where + " AND revision=? AND status='running'", (*key, claim_revision))
        raise
    with _database(store) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("UPDATE teacher_reviews SET status=?, revision=revision+1, lease_expires=NULL, "
                      "secondary_json=?, receipt_json=? WHERE " + where +
                      " AND revision=? AND status='running' AND lease_expires>?",
                      (receipt["status"], secondary_json, _json(receipt), *key, claim_revision, time.time())).rowcount != 1:
            raise ValueError("review lease expired or changed")
    return receipt
