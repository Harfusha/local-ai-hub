from __future__ import annotations

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore


def _sample(index: int, *tasks: str) -> dict:
    return {
        "task_types": list(tasks or ("decision",)),
        "input": {"typed": {"size": index}},
        "allowed_options": ["safe", "expanded"],
        "contract_version": "decision.v1",
        "model_version": "baseline.v1",
        "group_id": f"repository-{index}",
        "provenance": {"source": "authorized-local-fixture", "source_id": f"fixture-{index}"},
        "quality": {"status": "unreviewed"},
    }


def test_summary_counts_stages_and_shared_task_types_without_sample_payload(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    first = store.record(_sample(1, "decision", "retrieval"), capture_authorized=True)
    second = store.record(_sample(2, "decision"), capture_authorized=True)
    store.transition(first["record_id"], "normalized", {"normalizer": "fixture-v1"})

    assert store.summary() == {
        "example_count": 2,
        "by_stage": {"raw": 1, "normalized": 1, "candidate": 0, "approved": 0, "rejected": 0},
        "by_task_type": {"decision": 2, "retrieval": 1},
    }
    assert "sample" not in store.summary()
    assert second["record_id"] != first["record_id"]


def test_get_record_requires_authorization_and_returns_exact_event_history(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    inserted = store.record(_sample(3), capture_authorized=True)
    store.transition(inserted["record_id"], "normalized", {"normalizer": "fixture-v1"})
    with pytest.raises(PermissionError, match="authorized local retrieval"):
        store.get_record(inserted["record_id"], retrieval_authorized=False)
    with pytest.raises(ValueError, match="exact pipeline record identifier"):
        store.get_record("../" + inserted["record_id"], retrieval_authorized=True)

    record = store.get_record(inserted["record_id"], retrieval_authorized=True)
    assert record is not None
    assert record["sample"] == _sample(3)
    assert [event["stage"] for event in record["events"]] == ["raw", "normalized"]
    assert record["events"][1]["normalizer"] == "fixture-v1"


def test_delete_removes_exact_record_and_events_and_is_idempotent(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    first = store.record(_sample(4), capture_authorized=True)
    second = store.record(_sample(5), capture_authorized=True)
    with pytest.raises(PermissionError, match="authorized local deletion"):
        store.delete_record(first["record_id"], deletion_authorized=False)
    with pytest.raises(ValueError, match="exact pipeline record identifier"):
        store.delete_record("fixture-4", deletion_authorized=True)

    assert store.delete_record(first["record_id"], deletion_authorized=True) is True
    assert store.delete_record(first["record_id"], deletion_authorized=True) is False
    assert store.get_record(first["record_id"], retrieval_authorized=True) is None
    assert store.get_record(second["record_id"], retrieval_authorized=True) is not None
    assert store.summary()["example_count"] == 1
