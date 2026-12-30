from __future__ import annotations

from local_ai_hub.app_status import AppStatusMixin
from local_ai_hub.model_pipeline import ModelPipelineStore


def test_pipeline_status_reports_real_empty_store_counts(tmp_path):
    app = AppStatusMixin()
    app.model_pipeline = ModelPipelineStore(tmp_path / "pipeline.sqlite3")

    assert app._model_training_pipeline_status() == {
        "storage_status": "available",
        "example_count": 0,
        "by_stage": {
            "raw": 0,
            "normalized": 0,
            "candidate": 0,
            "approved": 0,
            "rejected": 0,
        },
        "by_task_type": {},
    }


def test_pipeline_status_reports_persisted_counts_without_samples(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    row = store.record({
        "task_types": ["decision", "retrieval"],
        "input": {"typed": True},
        "contract_version": "v1",
        "group_id": "group-1",
        "provenance": {"source": "authorized-local"},
    }, capture_authorized=True)
    store.transition(row["record_id"], "normalized", {"normalizer": "v1"})
    app = AppStatusMixin()
    app.model_pipeline = store

    result = app._model_training_pipeline_status()
    assert result == {
        "storage_status": "available",
        "example_count": 1,
        "by_stage": {"raw": 0, "normalized": 1, "candidate": 0, "approved": 0, "rejected": 0},
        "by_task_type": {"decision": 1, "retrieval": 1},
    }
    assert "sample" not in result


def test_pipeline_status_never_replaces_storage_failure_with_zero_counts():
    class BrokenStore:
        @staticmethod
        def summary():
            raise OSError("private storage path detail")

    app = AppStatusMixin()
    app.model_pipeline = BrokenStore()

    assert app._model_training_pipeline_status() == {
        "storage_status": "unavailable",
        "error_type": "OSError",
    }


def test_pipeline_status_marks_uninitialized_store_unavailable():
    app = AppStatusMixin()

    assert app._model_training_pipeline_status() == {
        "storage_status": "unavailable",
        "error_type": "not_initialized",
    }
