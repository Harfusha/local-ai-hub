from __future__ import annotations

from local_ai_hub.app_status import AppStatusMixin
from local_ai_hub.model_pipeline import ModelPipelineStore


def test_pipeline_status_reports_real_empty_store_counts(tmp_path):
    app = AppStatusMixin()
    app.model_pipeline = ModelPipelineStore(tmp_path / "pipeline.sqlite3")

    result = app._model_training_pipeline_status()
    assert result.pop("teacher_route") == {"status": "disabled", "tasks": []}
    assert result.pop("capture_configuration") == {
        "enabled": False, "mode": "metadata", "personal_root_count": 0, "personal_code_root_count": 0,
    }
    review = result.pop("role_review")
    assert review["status"] == "available" and review["qualification"] == "not_assessed"
    assert all(role == {"stages": {}, "groups_by_stage": {}, "approved_groups": 0,
                        "unbound_approved_examples": 0}
               for role in review["roles"].values())
    assert result == {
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
        "teacher_queue_count": 0,
        "teacher_queue_by_status": {"queued": 0, "running": 0, "paused": 0,
                                    "verified": 0, "abstained": 0, "cancelled": 0},
        "training_job_count": 0,
        "training_jobs_by_status": {"cancelled": 0, "complete": 0, "failed": 0,
                                     "paused": 0, "queued": 0, "running": 0},
    }


def test_pipeline_status_exposes_teacher_route_readiness_without_model_identity(tmp_path):
    app = AppStatusMixin()
    app.model_pipeline = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    app.config = {"training_capture": {
        "enabled": True,
        "mode": "personal",
        "personal_roots": ["C:/private/project"],
        "personal_code_roots": [],
        "teacher": {
            "enabled": True,
            "by_task": {"embedding": {"model": "private-model-tag", "revision": "a" * 64}},
        },
    }}

    result = app._model_training_pipeline_status()
    assert result["teacher_route"] == {"status": "configured", "tasks": ["embedding"]}
    assert result["capture_configuration"] == {
        "enabled": True, "mode": "personal", "personal_root_count": 1, "personal_code_root_count": 0,
    }
    assert "private-model-tag" not in repr(result)
    assert "C:/private/project" not in repr(result)


def test_pipeline_status_reports_missing_enabled_teacher_route(tmp_path):
    app = AppStatusMixin()
    app.model_pipeline = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    app.config = {"training_capture": {"teacher": {"enabled": True}}}

    assert app._model_training_pipeline_status()["teacher_route"] == {
        "status": "missing", "tasks": [],
    }


def test_pipeline_status_reports_persisted_counts_without_samples(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    row = store.record({
        "task_types": ["decision", "retrieval"],
        "role": "context_budget",
        "input": {"typed": True},
        "allowed_options": ["compact", "standard"],
        "contract_version": "v1",
        "group_id": "group-1",
        "provenance": {"source": "authorized-local"},
    }, capture_authorized=True)
    store.transition(row["record_id"], "normalized", {"normalizer": "v1"})
    store.enqueue_teacher(row["record_id"], "decision", capture_authorized=True)
    store.save_job("job-queued", {"task": "decision_model"}, "a" * 64, "queued")
    store.save_job("job-complete", {"task": "embedding_nomic_contrastive"}, "b" * 64, "queued")
    revision = store.save_job(
        "job-complete", {"task": "embedding_nomic_contrastive"}, "b" * 64, "running", expected_revision=1,
    )
    store.save_job(
        "job-complete", {"task": "embedding_nomic_contrastive"}, "b" * 64, "complete", expected_revision=revision,
    )
    app = AppStatusMixin()
    app.model_pipeline = store

    result = app._model_training_pipeline_status()
    review = result.pop("role_review")
    assert review["roles"]["decision"]["stages"] == {"normalized": 1}
    assert review["roles"]["decision"]["approved_groups"] == 0
    assert result == {
        "storage_status": "available",
        "teacher_route": {"status": "disabled", "tasks": []},
        "capture_configuration": {
            "enabled": False, "mode": "metadata", "personal_root_count": 0, "personal_code_root_count": 0,
        },
        "example_count": 1,
        "by_stage": {"raw": 0, "normalized": 1, "candidate": 0, "approved": 0, "rejected": 0},
        "by_task_type": {"decision": 1, "retrieval": 1},
        "teacher_queue_count": 1,
        "teacher_queue_by_status": {"queued": 1, "running": 0, "paused": 0,
                                    "verified": 0, "abstained": 0, "cancelled": 0},
        "training_job_count": 2,
        "training_jobs_by_status": {"cancelled": 0, "complete": 1, "failed": 0,
                                     "paused": 0, "queued": 1, "running": 0},
    }
    assert "sample" not in result


def test_pipeline_status_separates_role_approvals_and_unavailable_review(tmp_path, monkeypatch):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    row = store.record({
        "task_types": ["decision", "embedding"], "input": {"source": "synthetic"},
        "contract_version": "fixture-v1", "group_id": "group",
        "provenance": {"source": "synthetic-fixture"},
    }, capture_authorized=True)
    store.transition(row["record_id"], "normalized", {"normalizer": "fixture"})
    store.transition(row["record_id"], "candidate", {"task": "embedding", "teacher_verified": True})
    store.transition(row["record_id"], "approved", {"reviewer": "fixture", "reason": "checked", "label": "{}"})
    app = AppStatusMixin()
    app.model_pipeline = store
    review = app._model_training_pipeline_status()["role_review"]
    assert review["roles"]["embedding"]["approved_groups"] == 0
    assert review["roles"]["embedding"]["unbound_approved_examples"] == 1
    assert review["roles"]["decision"]["approved_groups"] == 0
    assert review["roles"]["decision"]["unbound_approved_examples"] == 1

    def fail(*_args):
        raise OSError("private path")

    monkeypatch.setattr("local_ai_hub.pipeline_readiness.role_review_counts", fail)
    result = app._model_training_pipeline_status()
    assert result["storage_status"] == "available"
    assert result["role_review"] == {"status": "unavailable", "error_type": "OSError"}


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
        "teacher_route": {"status": "disabled", "tasks": []},
    }


def test_pipeline_status_marks_uninitialized_store_unavailable():
    app = AppStatusMixin()

    assert app._model_training_pipeline_status() == {
        "storage_status": "unavailable",
        "error_type": "not_initialized",
        "teacher_route": {"status": "disabled", "tasks": []},
    }
