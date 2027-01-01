from __future__ import annotations

import pytest

from local_ai_hub.classical_decisions import LinearDecisionModel
from local_ai_hub.decision_artifacts import activate_candidate
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from local_ai_hub.laya_decisions import allowed_decision_options
from tools.model_training.orchestrator_adapters import (
    enqueue_classical_decision,
    register_classical_decision_trainer,
    run_classical_decision,
)


def test_capture_review_manifest_train_and_fail_closed_activation(tmp_path):
    store = ModelPipelineStore(tmp_path / "model-training" / "pipeline.sqlite3")
    options = list(allowed_decision_options("context_budget"))
    for index in range(100):
        label = "compact" if index % 2 == 0 else "standard"
        request = f"synthetic context budget case {index}"
        sample = {
            "task_types": ["context_budget"],
            "role": "context_budget",
            "input": {
                "request": request,
                "features": {
                    "current_tokens": (500 + index * 20 if label == "compact" else 6000 + index * 100),
                    "request_class": "code" if label == "compact" else "text",
                },
            },
            "allowed_options": options,
            "contract_version": "laya-decision-v1",
            "model_version": "deterministic-baseline",
            "result": "synthetic baseline response",
            "group_id": f"synthetic-group-{index}",
            "provenance": {"source": "synthetic-fixture", "source_id": f"fixture-{index}"},
            "quality": {"status": "unreviewed"},
        }
        record = store.record(sample, capture_authorized=True)
        store.transition(record["record_id"], "normalized", {"fixture": "synthetic-v1"})
        store.transition(record["record_id"], "candidate", {"fixture": "synthetic-v1"})
        store.transition(record["record_id"], "approved", {
            "reviewer": "synthetic-fixture-reviewer",
            "reason": "Synthetic human-reviewed label; not production evidence.",
            "label": label,
            "human_approved": True,
            "decision": "human_approved",
        })

    manifest = store.build_manifest(task_type="context_budget")
    orchestrator = TrainingOrchestrator(store)
    candidate_path = tmp_path / "candidate.json"
    training_report_path = tmp_path / "training-report.json"
    register_classical_decision_trainer(
        orchestrator,
        manifest=manifest,
        role="context_budget",
        artifact_path=candidate_path,
        report_path=training_report_path,
        output_root=tmp_path,
        model_store_root=tmp_path,
    )
    queued = enqueue_classical_decision(
        orchestrator, "synthetic-decision-e2e", manifest, role="context_budget",
    )
    receipt = run_classical_decision(
        orchestrator, "synthetic-decision-e2e", admit=lambda _recipe: True,
    )

    loaded = LinearDecisionModel.load(candidate_path)
    assert loaded.predict({"current_tokens": 500, "request_class": "code"}, loaded.options).suggestion == "compact"
    assert queued["state"] == "queued"
    assert receipt["state"] == "complete"
    assert receipt["qualification"] == "training_only_not_qualified"
    assert receipt["activation"] == "not_performed"
    assert receipt["test"]["count"] > 0
    assert len(manifest["examples"]) == 100
    assert store.summary()["teacher_queue_by_status"].get("verified", 0) == 0

    with pytest.raises(ValueError, match="qualification report"):
        activate_candidate(
            tmp_path,
            role="context_budget",
            artifact_path="candidate.json",
            qualification_path="training-report.json",
            contract_version="laya-decision-v1",
            operator_reason="fixture cannot activate",
            operator_approved=True,
            expected_revision=0,
            model_store_dir=tmp_path,
        )
    assert store.summary()["by_stage"]["approved"] == 100
