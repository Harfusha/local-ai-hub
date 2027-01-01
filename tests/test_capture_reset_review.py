import time

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.teacher_review_queue import _database


def test_record_deletion_does_not_interrupt_active_teacher_or_review(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    record = store.record({
        "task_types": ["embedding"], "input": {"query": "synthetic"},
        "group_id": "fixture", "contract_version": "v1", "provenance": {"source": "synthetic"},
    }, capture_authorized=True)["record_id"]
    queue = store.enqueue_teacher(record, "embedding", capture_authorized=True)["queue_id"]
    store.claim_teacher_job(queue, "fixture-worker", lease_seconds=300)
    with pytest.raises(ValueError, match="running teacher jobs"):
        store.delete_record(record, deletion_authorized=True)
    with store._connect() as db:
        db.execute("UPDATE teacher_queue SET status='verified', lease_expires=NULL WHERE queue_id=?", (queue,))
    with _database(store) as db:
        db.execute("""INSERT INTO teacher_reviews
            (queue_id, reviewer_model, reviewer_revision, primary_sha256, status, revision, lease_expires)
            VALUES (?, 'fixture-reviewer', 'r1', ?, 'running', 2, ?)""", (queue, "a" * 64, time.time() + 300))
    with pytest.raises(ValueError, match="running teacher jobs"):
        store.delete_record(record, deletion_authorized=True)
    with _database(store) as db:
        db.execute("UPDATE teacher_reviews SET status='agreement', lease_expires=NULL")
    assert store.delete_record(record, deletion_authorized=True)


def test_reset_fences_active_and_changed_independent_reviews(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    record = store.record({
        "task_types": ["embedding"], "input": {"query": "synthetic"},
        "group_id": "fixture", "contract_version": "v1", "provenance": {"source": "synthetic"},
    }, capture_authorized=True)["record_id"]
    queue = store.enqueue_teacher(record, "embedding", capture_authorized=True)["queue_id"]
    before = store.capture_reset_plan()
    with _database(store) as db:
        db.execute("""INSERT INTO teacher_reviews
            (queue_id, reviewer_model, reviewer_revision, primary_sha256, status, revision, lease_expires)
            VALUES (?, 'fixture-reviewer', 'r1', ?, 'running', 2, ?)""",
                   (queue, "a" * 64, time.time() + 300))
    running = store.capture_reset_plan()
    assert running["counts"]["teacher_reviews"] == 1
    assert running["active_teacher_jobs"] == 1
    with pytest.raises(ValueError, match="running teacher jobs"):
        store.reset_captured_data(running["plan_fingerprint"], deletion_authorized=True)
    with _database(store) as db:
        db.execute("UPDATE teacher_reviews SET status='agreement', revision=3, lease_expires=NULL")
    with pytest.raises(ValueError, match="plan changed"):
        store.reset_captured_data(before["plan_fingerprint"], deletion_authorized=True)
    with pytest.raises(ValueError, match="plan changed"):
        store.reset_captured_data(running["plan_fingerprint"], deletion_authorized=True)
    current = store.capture_reset_plan()
    result = store.reset_captured_data(current["plan_fingerprint"], deletion_authorized=True)
    assert result["deleted"]["teacher_reviews"] == 1
    assert store.get_record(record, retrieval_authorized=True) is None
