from __future__ import annotations

import pytest

from local_ai_hub.classical_decisions import LinearDecisionModel
from local_ai_hub.decision_artifacts import activate_candidate
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.laya_decisions import allowed_decision_options
from tools.model_training.train_decision_classical import train_manifest, write_artifact, write_report


def test_capture_review_manifest_train_and_fail_closed_activation(tmp_path):
    store = ModelPipelineStore(tmp_path / "model-training" / "pipeline.sqlite3")
    options = list(allowed_decision_options("context_budget"))
    for index in range(100):
        label = "compact" if index % 2 == 0 else "standard"
        sample = {
            "task_types": ["context_budget"],
            "role": "context_budget",
            "input": {"features": {
                "current_tokens": (500 if label == "compact" else 6000) + index,
                "request_class": "code" if label == "compact" else "text",
            }},
            "allowed_options": options,
            "contract_version": "laya-decision-v1",
            "model_version": "deterministic-baseline",
            "group_id": f"synthetic-private-free-project-{index}",
            "provenance": {"source": "synthetic-fixture", "source_id": f"fixture-{index}"},
            "quality": {"status": "unreviewed"},
        }
        record = store.record(sample, capture_authorized=True)
        store.transition(record["record_id"], "normalized", {"normalizer": "typed-v1"})
        store.transition(record["record_id"], "candidate", {"reason": "synthetic-fixture-only"})
        store.transition(record["record_id"], "approved", {
            "reviewer": "fixture-reviewer",
            "reason": "mechanical pipeline fixture; not production evidence",
            "label": label,
        })

    manifest = store.build_manifest(task_type="context_budget")
    artifact, report = train_manifest(manifest, role="context_budget", seed=17)
    candidate_path = tmp_path / "candidate.json"
    training_report_path = tmp_path / "training-report.json"
    artifact_sha = write_artifact(candidate_path, artifact)
    report["artifact_sha256"] = artifact_sha
    write_report(training_report_path, report)

    loaded = LinearDecisionModel.load(candidate_path)
    assert loaded.predict({"current_tokens": 500, "request_class": "code"}, loaded.options).suggestion == "compact"
    assert report["qualification"] == "training_only_not_qualified"
    assert report["test"]["count"] > 0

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
        )
    assert store.summary()["by_stage"]["approved"] == 100
