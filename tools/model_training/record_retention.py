"""Inspect managed dataset references before removing a captured example."""
import hashlib
import json
import os
import re

_RECORD_ID = re.compile(r"[0-9a-f]{32}\Z")
_MAX_MANIFEST_BYTES = 128 * 1024 * 1024


def record_export_impact(store, record_id: str) -> dict:
    """Return references only. Custom exports and model weights are out of scope."""
    if type(record_id) is not str or not _RECORD_ID.fullmatch(record_id):
        raise ValueError("record_id must be an exact pipeline record identifier")
    with store._connect() as db:
        found = db.execute("SELECT 1 FROM examples WHERE record_id=?", (record_id,)).fetchone() is not None
    identity, exports = store._managed_dataset_exports()
    affected = []
    with store._hold_managed_dataset_directory(identity) as (current, handle):
        if current != identity:
            raise ValueError("managed dataset directory changed during inspection")
        for item in exports:
            if item["size_bytes"] > _MAX_MANIFEST_BYTES:
                raise ValueError("managed dataset exceeds inspection limit")
            path = store.path.parent / "datasets" / item["name"]
            if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                raise ValueError("managed dataset export changed during inspection")
            if os.name != "nt":
                descriptor = os.open(item["name"], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=handle)
                stream = os.fdopen(descriptor, "rb")
            else:
                stream = path.open("rb")
            with stream:
                raw = stream.read(_MAX_MANIFEST_BYTES + 1)
            if len(raw) != item["size_bytes"] or hashlib.sha256(raw).hexdigest() != item["sha256"]:
                raise ValueError("managed dataset export changed during inspection")
            manifest = json.loads(raw)
            examples = manifest.get("examples") if isinstance(manifest, dict) else None
            if not isinstance(examples, list) or any(not isinstance(row, dict) for row in examples):
                raise ValueError("managed dataset export has invalid examples")
            if any(row.get("record_id") == record_id for row in examples):
                affected.append(dict(item))
    return {"record_id": record_id, "found": found, "managed_exports": affected,
            "custom_exports_assessed": False, "trained_artifacts_assessed": False, "deleted": False}


def capture_retention_plan(store, *, as_of: int, min_age_seconds: int, limit: int = 1000) -> dict:
    """Preview old capture metadata only. This plan cannot authorize deletion.

    Both creation and last update must precede the fixed cutoff. Managed
    exports, custom exports and trained artifacts need separate impact review.
    """
    from .data_readiness import _ReadOnlyPipeline

    if (type(as_of) is not int or type(min_age_seconds) is not int
            or not 0 < min_age_seconds <= as_of <= 253402300799
            or type(limit) is not int or not 1 <= limit <= 1000):
        raise ValueError("explicit valid as-of, positive age and limit 1..1000 required")
    cutoff = as_of - min_age_seconds
    readonly = _ReadOnlyPipeline(store.path)
    with readonly._connect() as db:
        # Bound work even on an unindexed or unexpectedly large database.
        steps = 0

        def progress():
            nonlocal steps
            steps += 1
            return int(steps > 2000)

        db.set_progress_handler(progress, 1000)
        db.execute("BEGIN")
        try:
            rows = db.execute(
                "SELECT record_id,exact_sha256,stage,created_at,updated_at FROM examples "
                "WHERE created_at < ? AND updated_at < ? ORDER BY record_id LIMIT ?",
                (cutoff, cutoff, limit + 1),
            ).fetchall()
            if len(rows) > limit:
                raise ValueError("retention candidate limit exceeded; narrow the age cutoff")
            records = [dict(row) for row in rows]
            ids = [row["record_id"] for row in records]
            queues = []
            reviews = []
            has_reviews = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='teacher_reviews'"
            ).fetchone() is not None
            # Query in bounded chunks below SQLite's parameter limit.
            for start in range(0, len(ids), 200):
                chunk = ids[start:start + 200]
                placeholders = ",".join("?" for _ in chunk)
                remaining = 3001 - len(queues) - len(reviews)
                found = db.execute(
                    "SELECT queue_id,record_id,status,revision,lease_expires FROM teacher_queue "
                    f"WHERE record_id IN ({placeholders}) ORDER BY queue_id LIMIT ?",
                    (*chunk, remaining),
                ).fetchall()
                queues.extend(dict(row) for row in found)
                if len(queues) + len(reviews) > 3000:
                    raise ValueError("retention teacher metadata limit exceeded")
                if has_reviews:
                    remaining = 3001 - len(queues) - len(reviews)
                    found = db.execute(
                        "SELECT q.record_id,r.queue_id,r.reviewer_model,r.reviewer_revision,"
                        "r.primary_sha256,r.status,r.revision,r.lease_expires "
                        "FROM teacher_reviews r JOIN teacher_queue q ON q.queue_id=r.queue_id "
                        f"WHERE q.record_id IN ({placeholders}) "
                        "ORDER BY r.queue_id,r.reviewer_model,r.reviewer_revision,r.primary_sha256 LIMIT ?",
                        (*chunk, remaining),
                    ).fetchall()
                    reviews.extend(dict(row) for row in found)
                    if len(queues) + len(reviews) > 3000:
                        raise ValueError("retention teacher metadata limit exceeded")
        except Exception as exc:
            import sqlite3

            if isinstance(exc, sqlite3.OperationalError) and "interrupted" in str(exc):
                raise ValueError("retention database scan budget exceeded") from exc
            raise
    # Running jobs remain blocked even if their lease expired at the fixed
    # evaluation time. Queued and paused jobs also retain pending work.
    terminal = {"verified", "abstained", "cancelled", "agreement", "disagreement", "invalid"}
    blocked = sorted({row["record_id"] for row in queues + reviews if row["status"] not in terminal})
    active = [
        {"queue_id": row["queue_id"], "record_id": row["record_id"], "kind": kind,
         "lease_expires": row["lease_expires"]}
        for kind, group in (("primary", queues), ("review", reviews))
        for row in group if row["status"] == "running"
        and isinstance(row["lease_expires"], (int, float)) and row["lease_expires"] > as_of
    ]
    snapshot = {
        "schema": "capture-retention-plan.v1", "as_of": as_of,
        "min_age_seconds": min_age_seconds, "cutoff": cutoff, "limit": limit,
        "database_identity_sha256": hashlib.sha256(str(readonly.path).encode("utf-8")).hexdigest(),
        "records": records, "teacher_queue": queues, "teacher_reviews": reviews,
        "teacher_reviews_table_present": has_reviews,
    }
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return {
        "schema": snapshot["schema"], "as_of": as_of, "min_age_seconds": min_age_seconds,
        "cutoff": cutoff, "limit": limit, "candidate_record_ids": ids,
        "blocked_by_pending_teacher": blocked, "active_teacher_leases": active,
        "plan_fingerprint": hashlib.sha256(encoded).hexdigest(),
        "managed_export_impact": "separate_record_impact_required",
        "custom_exports_assessed": False, "trained_artifacts_assessed": False,
        "deletion_authorized": False, "deleted": False,
    }
