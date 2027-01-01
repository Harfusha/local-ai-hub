"""Privacy and mode contract for aggregate training status GET."""

from __future__ import annotations

import json

from local_ai_hub import http_api_get
from local_ai_hub.http_api_get import HttpGetMixin
from local_ai_hub.http_route_registry import select_get_handler
from local_ai_hub.http_server import _http_mode_policy


class _CaptureHandler:
    def __init__(self) -> None:
        self.sent: tuple[int, dict] | None = None

    def _send(self, status_code: int, payload: dict) -> None:
        self.sent = (status_code, payload)


def test_training_status_projects_recent_receipts_without_runtime_claims(monkeypatch) -> None:
    from types import SimpleNamespace

    job = {
        "job_id": "job-one", "state": "complete", "revision": 4, "manifest_sha256": "a" * 64,
        "recipe": {"task_type": "preprocessing_sft", "trainer": "preprocessing_qwen_shared",
                   "private_path": "private-path"},
        "checkpoint": {"training_receipt": {"task_type": "preprocessing_sft",
                       "adapter_sha256": "b" * 64, "private_path": "private-path"}},
    }
    store = SimpleNamespace(
        list_training_jobs=lambda **_: [{"job_id": "job-one", "state": "complete", "revision": 4}],
        get_job=lambda _: job,
    )
    app = SimpleNamespace(config={}, model_pipeline=store, _model_training_pipeline_status=lambda: {
        "storage_status": "available", "example_count": 0, "by_stage": {},
        "teacher_queue_count": 0, "teacher_queue_by_status": {},
        "training_job_count": 1, "training_jobs_by_status": {"complete": 1},
    })
    monkeypatch.setattr(http_api_get.services_module, "APP", app)
    handler = _CaptureHandler()
    HttpGetMixin._handle_get_model_training_status(handler, {})
    lifecycle = handler.sent[1]["model_lifecycle"]
    assert lifecycle["preprocessing_qwen"]["artifact_status"] == "receipt_recorded"
    assert lifecycle["preprocessing_qwen"]["artifact_sha256"] == "b" * 64
    assert lifecycle["preprocessing_qwen"]["activation_status"] == "not_assessed"
    assert lifecycle["preprocessing_qwen"]["qualification_status"] == "not_assessed"
    assert lifecycle["embedding_nomic"]["artifact_status"] == "not_assessed"
    assert "private-path" not in json.dumps(handler.sent[1])
    job["revision"] = 5
    assert http_api_get._training_recent_artifacts(store, [{"job_id": "job-one", "state": "complete", "revision": 4}]) == {}


def test_training_status_is_aggregate_only_and_gaming_read(monkeypatch) -> None:
    status = {
        "storage_status": "available",
        "example_count": 5,
        "by_stage": {"normalized": 3, "approved": 2},
        "by_task_type": {"private-task-name": 5},
        "teacher_queue_count": 4,
        "teacher_queue_by_status": {"queued": 2, "running": 1, "verified": 1},
        "training_job_count": 5,
        "training_jobs_by_status": {"queued": 1, "running": 1, "paused": 1, "complete": 1, "failed": 1},
        "role_review": {
            "status": "available",
            "qualification": "not_assessed",
            "roles": {
                "nomic": {
                    "stages": {"normalized": 2, "approved": 1},
                    "approved_groups": 1,
                    "unbound_approved_examples": 0,
                    "private_input": "C:/private/train.jsonl",
                    "label": "secret-label",
                },
            },
        },
        "secret": "hf_private_token",
        "teacher_response_body": "private teacher output",
    }
    monkeypatch.setattr(
        http_api_get.services_module,
        "APP",
        type("App", (), {"_model_training_pipeline_status": staticmethod(lambda: status)})(),
    )
    handler = _CaptureHandler()

    assert select_get_handler("/api/model-training/status") == "_handle_get_model_training_status"
    assert _http_mode_policy("GET", "/api/model-training/status") == "gaming_read"
    HttpGetMixin._handle_get_model_training_status(handler, {})

    assert handler.sent is not None
    code, body = handler.sent
    assert code == 200
    assert body["storage_status"] == "available"
    assert body["roles"]["nomic"]["approved_groups"] == 1
    assert body["examples"] == {"total": 5, "by_stage": {"approved": 2, "normalized": 3}}
    assert body["teacher_queue"] == {
        "total": 4,
        "items": None,
        "by_status": {"queued": 2, "running": 1, "verified": 1},
    }
    assert body["training_jobs"] == {
        "items": None,
        "total": 5,
        "open": 3,
        "by_state": {"complete": 1, "failed": 1, "paused": 1, "queued": 1, "running": 1},
    }
    assert body["qualification_status"] == "not_assessed"
    assert body["artifact_status"] == "not_assessed"
    assert body["activation_status"] == "not_assessed"
    serialized = json.dumps(body)
    for private_value in (
        "C:/private/train.jsonl", "secret-label", "hf_private_token", "private teacher output",
        "private-task-name",
    ):
        assert private_value not in serialized


def test_training_status_exposes_sanitized_decision_artifact_state(monkeypatch) -> None:
    status = {
        "storage_status": "available",
        "example_count": 0,
        "by_stage": {},
        "by_task_type": {},
        "teacher_queue_count": 0,
        "teacher_queue_by_status": {},
        "training_job_count": 0,
        "training_jobs_by_status": {},
        "role_review": {"status": "available", "qualification": "not_assessed", "roles": {}},
    }
    artifact_status = {
        "status": "available",
        "revision": 4,
        "runtime_execution": [],
        "roles": {
            "decision": {
                "status": "files_verified",
                "contract_version": "laya-decision-v1",
                "qualification_id": "qual-4",
                "artifact_sha256": "a" * 64,
                "activated_revision": 3,
                "artifact_path": "C:/private/weights/decision.json",
            },
            "bad/path": {"status": "files_verified", "artifact_sha256": "b" * 64},
            "preprocessing": {"status": []},
        },
        "private": "C:/private/state.sqlite",
    }
    monkeypatch.setattr(
        http_api_get.services_module,
        "APP",
        type("App", (), {
            "_model_training_pipeline_status": staticmethod(lambda: status),
            "_decision_artifact_status": staticmethod(lambda: artifact_status),
        })(),
    )
    handler = _CaptureHandler()

    HttpGetMixin._handle_get_model_training_status(handler, {})

    assert handler.sent is not None
    code, body = handler.sent
    assert code == 200
    assert body["decision_artifacts"] == {
        "status": "available",
        "revision": 4,
        "roles": {
            "decision": {
                "status": "files_verified",
                "contract_version": "laya-decision-v1",
                "qualification_id": "qual-4",
                "artifact_sha256": "a" * 64,
                "activated_revision": 3,
            },
            "preprocessing": {"status": "unknown"},
        },
        "runtime_execution": "not_assessed",
    }
    serialized = json.dumps(body)
    assert "C:/private/weights/decision.json" not in serialized
    assert "C:/private/state.sqlite" not in serialized
    assert body["model_lifecycle"]["decision"] == {
        "artifact_status": "files_verified",
        "qualification_status": "id_recorded",
        "benchmark_status": "not_assessed",
        "hardware_compatibility_status": "not_assessed",
        "activation_status": "revision_recorded",
        "artifact_sha256": "a" * 64,
        "qualification_id": "qual-4",
        "activated_revision": 3,
    }
    assert body["model_lifecycle"]["embedding_nomic"]["benchmark_status"] == "not_assessed"
    assert body["model_lifecycle"]["embedding_nomic"]["hardware_compatibility_status"] == "not_assessed"
    assert body["model_lifecycle"]["preprocessing_qwen"]["artifact_status"] == "not_assessed"
    assert body["model_lifecycle"]["preprocessing_gemma"]["activation_status"] == "not_assessed"


def test_training_status_unavailable_does_not_report_zero_counts(monkeypatch) -> None:
    monkeypatch.setattr(
        http_api_get.services_module,
        "APP",
        type("App", (), {"_model_training_pipeline_status": staticmethod(lambda: {"storage_status": "unavailable", "path": "C:/private/state.sqlite"})})(),
    )
    handler = _CaptureHandler()

    HttpGetMixin._handle_get_model_training_status(handler, {})

    assert handler.sent is not None
    code, body = handler.sent
    assert code == 200
    assert body["storage_status"] == "unavailable"
    assert body["roles"] is None
    assert body["examples"] is None
    assert body["teacher_queue"] is None
    assert body["training_jobs"] is None
    assert body["decision_artifacts"]["status"] == "unavailable"
    assert body["model_lifecycle"]["decision"]["artifact_status"] == "unavailable"
    assert body["model_lifecycle"]["embedding_nomic"]["artifact_status"] == "not_assessed"
    assert body["qualification_status"] == "not_assessed"
    assert body["artifact_status"] == "not_assessed"
    assert body["activation_status"] == "not_assessed"
    assert "path" not in json.dumps(body)


def test_capture_configuration_is_sanitized_and_not_a_collection_claim(monkeypatch) -> None:
    config = {"training_capture": {
        "enabled": True, "mode": "personal",
        "personal_roots": ["C:/private/project"],
        "personal_code_roots": ["C:/private/project/src"],
    }}
    monkeypatch.setattr(
        http_api_get.services_module, "APP", type("App", (), {"config": config})()
    )
    handler = _CaptureHandler()
    HttpGetMixin._handle_get_model_training_status(handler, {})
    assert handler.sent is not None
    body = handler.sent[1]
    assert body["capture_configuration"] == {
        "enabled": True, "mode": "personal", "teacher_enabled": False, "configured_root_count": 1,
        "configured_code_root_count": 1, "effective_personal_root_count": None,
        "content_capture_configured": True, "content_capture_status": "not_assessed",
    }
    assert body["storage_status"] == "unavailable"
    assert "private" not in json.dumps(body)


def test_capture_configuration_fails_closed() -> None:
    helper = http_api_get._training_capture_configuration
    assert helper(None) is None
    assert helper({"training_capture": {"enabled": "false"}}) is None
    capture = {"enabled": False, "mode": "personal", "personal_roots": ["private"],
               "personal_code_roots": []}
    assert helper({"training_capture": capture})["content_capture_configured"] is False
    assert helper({"training_capture": capture})["teacher_enabled"] is False
    capture["teacher"] = {"enabled": True}
    assert helper({"training_capture": capture})["teacher_enabled"] is True
    capture.update(enabled=True, personal_roots=["private"])
    assert helper({"training_capture": capture})["content_capture_configured"] is False
    capture["personal_code_roots"] = ["private/src"]
    assert helper({"training_capture": capture})["content_capture_configured"] is True
    empty_collector = type("Collector", (), {
        "enabled": True, "mode": "personal", "personal_roots": set(),
    })()
    active_store = type("Store", (), {"state_store": type("State", (), {"enabled": True})()})()
    active_collector = type("Collector", (), {
        "enabled": True, "mode": "personal", "personal_roots": {"C:/secret"},
        "_retrieval_store": active_store,
    })()
    assert helper({"training_capture": capture}, empty_collector)["content_capture_status"] == "not_active"
    active = helper({"training_capture": capture}, active_collector)
    assert active["content_capture_status"] == "active"
    assert active["effective_personal_root_count"] == 1
    assert "secret" not in json.dumps(active)
    unbound_collector = type("Collector", (), {
        "enabled": True, "mode": "personal", "personal_roots": {"C:/secret"},
    })()
    assert helper({"training_capture": capture}, unbound_collector)["content_capture_status"] == "not_active"


def test_training_status_projects_nomic_holdout_metrics_without_receipt_payload(monkeypatch) -> None:
    from types import SimpleNamespace

    job = {
        "job_id": "nomic-job", "state": "complete", "revision": 1,
        "manifest_sha256": "a" * 64,
        "recipe": {"task_type": "embedding_nomic_contrastive"},
        "checkpoint": {"training_receipt": {
            "task_type": "embedding_nomic_contrastive", "run_manifest_sha256": "a" * 64,
            "model_tree_sha256": "b" * 64,
            "baseline_holdout": {"256": {"triplet_accuracy": 0.6, "triplet_count": 8}},
            "candidate_holdout": {"256": {"triplet_accuracy": 0.75, "triplet_count": 8,
                                        "private_path": "C:/private/data"}},
        }},
    }
    store = SimpleNamespace(
        list_training_jobs=lambda **_: [{"job_id": "nomic-job", "state": "complete", "revision": 1}],
        get_job=lambda _job_id: job,
    )
    status = {
        "storage_status": "available", "example_count": 0, "by_stage": {},
        "teacher_queue_count": 0, "teacher_queue_by_status": {},
        "training_job_count": 1, "training_jobs_by_status": {"complete": 1},
    }
    app = SimpleNamespace(config={}, model_pipeline=store,
                          _model_training_pipeline_status=lambda: status)
    monkeypatch.setattr(http_api_get.services_module, "APP", app)

    handler = _CaptureHandler()
    HttpGetMixin._handle_get_model_training_status(handler, {})
    lifecycle = handler.sent[1]["model_lifecycle"]["embedding_nomic"]
    assert lifecycle["benchmark_status"] == "metrics_recorded"
    assert lifecycle["benchmark_metrics"] == {
        "baseline_holdout": {"256": {"triplet_accuracy": 0.6, "triplet_count": 8}},
        "candidate_holdout": {"256": {"triplet_accuracy": 0.75, "triplet_count": 8}},
    }
    assert lifecycle["qualification_status"] == "not_assessed"
    assert lifecycle["hardware_compatibility_status"] == "not_assessed"
    assert lifecycle["activation_status"] == "not_assessed"
    assert "private" not in json.dumps(handler.sent[1])
