"""Synthetic acceptance through the real Decision capture and training paths."""
from types import SimpleNamespace

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.teacher_adjudication import adjudicate_review
from local_ai_hub.teacher_review_queue import prepare_review, review_status, run_review
from local_ai_hub.training_teacher_worker import TeacherQueueWorker
from tools.model_training.train_selected_decision import train_selected
from tools.model_training.train_decision_classical import train_manifest, write_artifact
from tools.model_training.prepare_decision_qualification import prepare
from tools.model_training.bind_classical_qualification import bind
from test_decision_pipeline_capture import _app


def test_request_capture_review_and_cpu_selection(tmp_path, monkeypatch):
    store = ModelPipelineStore(tmp_path / "synthetic.sqlite")
    app, root, _ = _app(tmp_path, monkeypatch, enabled=True, store=store)
    app.config["training_capture"]["decision_text_enabled"] = True
    app.laya_candidates._find_task = lambda task_id, *_: SimpleNamespace(task_id=task_id)
    for index in range(48):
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
    result = train_selected(manifest, "context_budget",
        {"min_macro_f1": 0, "min_coverage": 0, "max_false_accept_rate": 1},
        tmp_path / "models", include_tfidf=True)
    assert result["written"]
    assert len(result["selection"]["results"]) == 2
    assert result["selection"]["activation"] == "not_performed"
    baseline, _ = train_manifest(manifest, role="context_budget", evaluate_test=False)
    baseline_path = tmp_path / "baseline.json"
    write_artifact(baseline_path, baseline)
    candidate = tmp_path / "models" / "decision.json"
    config = prepare(manifest, "context_budget", baseline_path, candidate,
                     tmp_path / "shadow", {"coverage": 0.0})
    qualification = bind(manifest, tmp_path / "models" / "training.json", candidate,
                         baseline_path, config, evidence_class="synthetic-fixture")
    assert qualification["activation_eligible"] is False
