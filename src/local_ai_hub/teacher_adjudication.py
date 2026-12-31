"""Explicit local human decisions on independently reviewed teacher proposals."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import json
import sqlite3
import time

from .teacher_independent_review import compare_teacher_proposals
from .teacher_review_queue import _database, _hash, _json


def _key(queue_id, model, model_revision, primary_sha256):
    if (type(queue_id) is not str or len(queue_id) != 32
            or type(primary_sha256) is not str or len(primary_sha256) != 64
            or any(c not in "0123456789abcdef" for c in queue_id + primary_sha256)
            or any(type(v) is not str or not v.strip() or len(v) > 256 for v in (model, model_revision))):
        raise ValueError("invalid review identity")
    return queue_id, model, model_revision, primary_sha256


_WHERE = "queue_id=? AND reviewer_model=? AND reviewer_revision=? AND primary_sha256=?"


def review_detail(store, queue_id, model, model_revision, primary_sha256, *, retrieval_authorized=False):
    """Read private proposals only after explicit local retrieval authorization."""
    if retrieval_authorized is not True:
        raise PermissionError("explicit local proposal retrieval is required")
    key = _key(queue_id, model, model_revision, primary_sha256)
    uri = Path(store.path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM teacher_reviews WHERE " + _WHERE, key).fetchone()
        primary = db.execute("SELECT proposal_json FROM teacher_queue WHERE queue_id=?", (queue_id,)).fetchone()
    if row is None or primary is None:
        raise KeyError(queue_id)
    proposal = json.loads(primary["proposal_json"]) if primary["proposal_json"] else None
    if proposal is None or _hash(proposal) != primary_sha256:
        raise ValueError("primary proposal changed")
    return {"revision": row["revision"], "status": row["status"],
            "primary": proposal,
            "secondary": json.loads(row["secondary_json"]) if row["secondary_json"] else None,
            "receipt": json.loads(row["receipt_json"]) if row["receipt_json"] else None}


def adjudicate_review(store, queue_id, model, model_revision, primary_sha256, *,
                      expected_revision, decision, reviewer, reason, human_confirmed=False):
    """Atomically record an operator decision. Never infer human approval."""
    if human_confirmed is not True:
        raise PermissionError("explicit human review confirmation is required")
    if (type(expected_revision) is not int or expected_revision < 1
            or decision not in ("primary", "secondary", "reject")
            or any(type(v) is not str or not v.strip() or len(v) > 2000 for v in (reviewer, reason))):
        raise ValueError("invalid human review decision")
    key = _key(queue_id, model, model_revision, primary_sha256)
    with _database(store) as db:
        db.execute("BEGIN IMMEDIATE")
        review = db.execute("SELECT * FROM teacher_reviews WHERE " + _WHERE, key).fetchone()
        if review is None:
            raise KeyError(queue_id)
        if review["revision"] != expected_revision or review["status"] not in ("agreement", "disagreement", "invalid"):
            raise ValueError("review revision changed or review is incomplete")
        queue = db.execute("SELECT record_id, status, proposal_json FROM teacher_queue WHERE queue_id=?",
                           (queue_id,)).fetchone()
        if queue is None or queue["status"] != "verified":
            raise ValueError("primary proposal unavailable")
        example = db.execute("SELECT stage FROM examples WHERE record_id=?", (queue["record_id"],)).fetchone()
        if example is None or example["stage"] != "candidate":
            raise ValueError("only a candidate can be adjudicated")
        primary = json.loads(queue["proposal_json"])
        if _hash(primary) != primary_sha256:
            raise ValueError("primary proposal changed")
        receipt = json.loads(review["receipt_json"])
        chosen = None
        if decision != "reject":
            if review["status"] == "invalid" or not review["secondary_json"]:
                raise ValueError("invalid independent review cannot approve a candidate")
            secondary = json.loads(review["secondary_json"])
            source = primary["input"].get("source") if primary["task"] == "preprocessing" else None
            verified = compare_teacher_proposals(primary, secondary, source_text=source)
            if verified != receipt or verified["status"] not in ("agreement", "disagreement"):
                raise ValueError("review evidence changed")
            chosen = primary if decision == "primary" else secondary
        event = {"reviewer": reviewer, "reason": reason, "decision": decision,
                 "teacher_proposal_id": queue_id, "review_receipt": receipt,
                 "review_revision": expected_revision, "human_approved": chosen is not None}
        if chosen is not None:
            event["label"] = _json(chosen["label"])
            event["approved_proposal"] = chosen
        stage = "approved" if chosen is not None else "rejected"
        now = time.time()
        db.execute("UPDATE examples SET stage=?, updated_at=? WHERE record_id=?", (stage, now, queue["record_id"]))
        db.execute("INSERT INTO example_events(record_id, stage, event_json, created_at) VALUES (?, ?, ?, ?)",
                   (queue["record_id"], stage, _json(event), now))
    return {"record_id": queue["record_id"], "stage": stage, "human_approved": chosen is not None}
