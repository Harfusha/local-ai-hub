import threading

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_teacher_worker import _teacher_claim_heartbeat


def test_renewal_fences_owner_revision_and_expiry(tmp_path, monkeypatch):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    record = store.record({
        "task_types": ["embedding"], "group_id": "synthetic-group",
        "contract_version": "fixture-v1", "input": {"query": "synthetic query"},
        "provenance": {"source": "synthetic-fixture"},
    }, capture_authorized=True)
    queued = store.enqueue_teacher(record["record_id"], "embedding", capture_authorized=True)
    claim = store.claim_teacher_job(queued["queue_id"], "worker-a", lease_seconds=10)
    queue_id, revision = queued["queue_id"], claim["revision"]
    expiry = store.renew_teacher_claim(queue_id, "worker-a", revision, lease_seconds=20)
    assert expiry > claim["lease_expires"]
    with pytest.raises(ValueError):
        store.renew_teacher_claim(queue_id, "worker-b", revision, lease_seconds=20)
    with pytest.raises(ValueError):
        store.renew_teacher_claim(queue_id, "worker-a", revision + 1, lease_seconds=20)
    monkeypatch.setattr("local_ai_hub.model_pipeline.time.time", lambda: expiry + 1)
    with pytest.raises(ValueError):
        store.renew_teacher_claim(queue_id, "worker-a", revision, lease_seconds=20)


def test_heartbeat_reports_failure_and_stops_thread():
    attempted = threading.Event()

    class Store:
        def renew_teacher_claim(self, *args, **kwargs):
            attempted.set()
            raise ValueError("claim lost")

    with _teacher_claim_heartbeat(Store(), "queue", "worker", 1, 0.03) as check:
        assert attempted.wait(2)
        # The renewal callback may still be returning after setting the event.
        for thread in threading.enumerate():
            if thread.name == "teacher-claim-heartbeat":
                thread.join(2)
        with pytest.raises(ValueError, match="heartbeat failed"):
            check()
    assert not any(t.name == "teacher-claim-heartbeat" for t in threading.enumerate())
