"""Synthetic acceptance through the real Decision capture and training paths."""
from types import SimpleNamespace

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.teacher_adjudication import adjudicate_review
from local_ai_hub.teacher_review_queue import prepare_review, review_status, run_review
from local_ai_hub.training_teacher_worker import TeacherQueueWorker
from tools.model_training.train_selected_decision import train_selected
from test_decision_pipeline_capture import _app


def test_request_capture_review_cannot_claim_teacher_quality(tmp_path, monkeypatch):
    store = ModelPipelineStore(tmp_path / "synthetic.sqlite")
    applications = []
    for project in range(4):
        project_root = tmp_path / f"project-{project}"
        project_root.mkdir()
        applications.append(
            _app(project_root, monkeypatch, enabled=True, store=store)
        )
    project_ids = {
        str(root.resolve()): f"synthetic-project-{project}"
        for project, (_, root, _) in enumerate(applications)
    }
    monkeypatch.setattr(
        "local_ai_hub.retrieval_candidates.project_scope_id",
        lambda root: project_ids[str(root)],
    )
    monkeypatch.setattr(
        "local_ai_hub.retrieval_candidates.read_git_project_id",
        lambda root: project_ids[str(root)],
    )
    for app, _, _ in applications:
        app.config["training_capture"]["decision_text_enabled"] = True
        app.laya_candidates._find_task = lambda task_id, *_: SimpleNamespace(task_id=task_id)
    for index in range(48):
        app, root, _ = applications[index % len(applications)]
        task_id = f"synthetic-task-{index}"
        label = "compact" if index % 2 else "standard"
        result = app.evaluate_laya_decision({
            "action": "evaluate_decision", "task_id": task_id,
            "decision": {"category": "context_budget", "evidence_ids": ["E" + "a" * 20],
                         "options": ["compact", "standard"],
                         "state": {"current_tokens": str(500 + index * 10), "request_class": "code"},
                         "training_content": {"task_input": f"synthetic {label} example {index}"}},
        }, root=str(root), _server_baseline={
            "method": "repo_context_token_budget", "suggestion": "standard", "evidence_id": "E" + "a" * 20,
        })
        assert result["capture_status"] == "captured"
        queue = store.enqueue_teacher(result["capture_record_id"], "decision", capture_authorized=True)

        def generate(_task, _prompt):
            return {"ideal_output": label, "label": {"selected": label, "abstain": False},
                    "reason": "Synthetic fixture judgment.", "confidence": 0.9, "evidence": []}

        worker = TeacherQueueWorker(store, "fixture-worker", generate, model_id="primary",
                                    model_revision="r1", admit=lambda _: True)
        assert worker.run_one(queue["queue_id"])["status"] == "verified"
        handle = prepare_review(store, queue["queue_id"], "secondary", "r2")
        assert run_review(store, handle, generate)["status"] == "agreement"
        revision = review_status(store, queue["queue_id"])[0]["revision"]
        adjudicate_review(store, queue["queue_id"], "secondary", "r2", handle["primary_sha256"],
                          expected_revision=revision, decision="primary", reviewer="fixture-human",
                          reason="Synthetic fixture checked.", human_confirmed=True)
    manifest = store.build_manifest(task_type="context_budget")
    with pytest.raises(ValueError, match="pinned teacher quality evidence"):
        train_selected(manifest, "context_budget",
            {"min_macro_f1": 0, "min_coverage": 0, "max_false_accept_rate": 1},
            tmp_path / "models", include_tfidf=True)
    assert not (tmp_path / "models" / "decision.json").exists()
