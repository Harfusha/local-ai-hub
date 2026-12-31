import hashlib
import os

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from tools.model_training.revoke_retrieval_capture import revoke


def sample(root, query):
    digest = hashlib.sha256(os.path.normcase(str(root.resolve())).encode()).hexdigest()
    return {"task_types": ["embedding"], "role": "embedding_retrieval", "contract_version": "v1",
        "group_id": digest, "input": {"query": query, "candidate_ids": ["a", "b"],
            "candidate_texts": ["one", "two"]},
        "provenance": {"source": "authorized-local-rag", "repository_sha256": digest}}


def test_preview_exact_scope_and_atomic_revocation(tmp_path):
    root, other = tmp_path / "root", tmp_path / "other"
    root.mkdir()
    other.mkdir()
    database = tmp_path / "pipeline.sqlite3"
    store = ModelPipelineStore(database)
    first = store.record(sample(root, "first"), capture_authorized=True)
    queue = store.enqueue_teacher(first["record_id"], "embedding", capture_authorized=True)
    unrelated = store.record(sample(other, "other"), capture_authorized=True)
    preview = revoke(database, root)
    assert preview["record_count"] == 1 and preview["deleted"] == 0
    store.record(sample(root, "second"), capture_authorized=True)
    with pytest.raises(ValueError, match="scope changed"):
        revoke(database, root, confirm_plan=preview["plan_sha256"])
    current = revoke(database, root)
    claim = store.claim_teacher_job(queue["queue_id"], "worker")
    assert revoke(database, root)["running_teacher_jobs"] == 1
    with pytest.raises(ValueError, match="running teacher"):
        revoke(database, root, confirm_plan=current["plan_sha256"])
    store.pause_teacher_job(queue["queue_id"], "worker", expected_revision=claim["revision"])
    result = revoke(database, root, confirm_plan=current["plan_sha256"])
    assert result["deleted"] == 2
    assert store.get_record(first["record_id"], retrieval_authorized=True) is None
    assert store.get_teacher_job(queue["queue_id"], retrieval_authorized=True) is None
    assert store.get_record(unrelated["record_id"], retrieval_authorized=True) is not None


def test_preview_does_not_create_database(tmp_path):
    with pytest.raises(FileNotFoundError):
        revoke(tmp_path / "missing.sqlite3", tmp_path)
