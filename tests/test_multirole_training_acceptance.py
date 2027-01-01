"""CPU-only synthetic acceptance across the shared durable job store."""

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from tools.model_training import portable_reference
from tools.model_training.orchestrator_adapters import (
    enqueue_preprocessing_sft,
    register_preprocessing_sft_trainer,
    run_preprocessing_sft,
    enqueue_classical_decision,
    register_classical_decision_trainer,
    run_classical_decision,
)

from test_shared_training_pipeline_acceptance import _sample


def test_synthetic_roles_resume_from_shared_queue(tmp_path):
    database = tmp_path / "pipeline.sqlite3"
    store = ModelPipelineStore(database)
    for index in range(100):
        record = store.record(_sample(index), capture_authorized=True)
        store.transition(record["record_id"], "normalized", {"fixture": "synthetic-v1"})
        store.transition(record["record_id"], "candidate", {"fixture": "synthetic-v1"})
        store.transition(record["record_id"], "approved", {
            "reviewer": "synthetic-reviewer",
            "reason": "Synthetic acceptance fixture",
            "label": "compact" if index % 2 == 0 else "standard",
        })
    decision = store.build_manifest(task_type="context_budget")
    embedding = portable_reference.synthetic_manifest()
    # Exercise the preprocessing dispatch boundary with an explicit stub.
    # Native Qwen fitting is covered separately and requires local weights.
    preprocessing = tmp_path / "synthetic-run.json"
    preprocessing.write_text('{"task_type":"preprocessing_sft","backend":"transformers_lora","synthetic":true}', encoding="utf-8")
    calls = []

    def synthetic_preprocessing(path, *, allow_model_download):
        calls.append((path, allow_model_download))
        return {"task_type": "preprocessing_sft", "synthetic_stub": True}

    def workers(current_store):
        orchestrator = TrainingOrchestrator(current_store)
        register_classical_decision_trainer(
            orchestrator, manifest=decision, role="context_budget",
            artifact_path=tmp_path / "candidate.json",
            report_path=tmp_path / "report.json", output_root=tmp_path,
            model_store_root=tmp_path,
        )
        orchestrator.register(
            "portable_reference_embedding_smoke",
            portable_reference.orchestrator_adapter(embedding),
        )
        register_preprocessing_sft_trainer(orchestrator, train=synthetic_preprocessing)
        return orchestrator

    first = workers(store)
    enqueue_classical_decision(first, "decision-fixture", decision, role="context_budget")
    first.enqueue("embedding-fixture", {
        "trainer": "portable_reference_embedding_smoke",
    }, embedding["sha256"])

    # Reopen the store and register workers again as a fresh process would.
    enqueue_preprocessing_sft(first, "preprocessing-fixture", preprocessing)
    restarted_store = ModelPipelineStore(database)
    restarted = workers(restarted_store)
    with pytest.raises(ValueError, match="resource admission denied"):
        run_classical_decision(restarted, "decision-fixture", admit=lambda _: False)
    assert restarted_store.get_job("decision-fixture")["state"] == "queued"
    result = run_classical_decision(restarted, "decision-fixture", admit=lambda _: True)
    reference = restarted.run("embedding-fixture", admit=lambda _: True)
    preprocessing_result = run_preprocessing_sft(restarted, "preprocessing-fixture", admit=lambda _: True)
    assert result["state"] == reference["state"] == preprocessing_result["state"] == "complete"
    assert calls == [(preprocessing.resolve(), False)]
    assert preprocessing_result["training_receipt"]["synthetic_stub"] is True
    assert reference["synthetic_only"] is True
    assert reference["runtime_eligible"] is False
    assert reference["qualification"] == "not_qualified"
    assert restarted_store.get_job("decision-fixture")["manifest_sha256"] != embedding["sha256"]
    assert restarted.run("embedding-fixture", admit=lambda _: False)["reused"] is True
    assert run_classical_decision(restarted, "decision-fixture", admit=lambda _: False)["reused"] is True
