from __future__ import annotations

import pytest

from local_ai_hub.classical_decisions import LinearDecisionModel
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from tools.model_training.train_decision_classical import train_manifest, write_artifact, write_report


def test_shared_orchestrator_dispatches_registered_role_adapters(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    seen = []

    for trainer_id in ("decision_fixture", "nomic_fixture", "preprocessing_fixture"):
        def worker(job, trainer_id=trainer_id):
            seen.append((trainer_id, job["recipe"]["role"], job["manifest_sha256"]))
            return {"fixture_only": True, "worker": trainer_id}

        orchestrator.register(trainer_id, worker)
        recipe = {"trainer": trainer_id, "role": trainer_id.removesuffix("_fixture"), "seed": 1}
        job_id = f"job-{trainer_id}"
        orchestrator.enqueue(job_id, recipe, "a" * 64)
        completed = orchestrator.run(job_id)
        assert completed["state"] == "complete"
        assert completed["fixture_only"] is True
        assert store.get_job(job_id)["checkpoint"]["worker"] == trainer_id

    assert len(seen) == 3


def test_unregistered_worker_and_denied_admission_leave_job_queued(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    recipe = {"trainer": "nomic_v2_moe", "role": "nomic", "seed": 1}
    orchestrator.enqueue("nomic-job", recipe, "b" * 64)
    with pytest.raises(ValueError, match="no trainer adapter"):
        orchestrator.run("nomic-job")
    orchestrator.register("nomic_v2_moe", lambda _job: {"fixture_only": True})
    with pytest.raises(ValueError, match="admission denied"):
        orchestrator.run("nomic-job", admit=lambda _recipe: False)
    assert store.get_job("nomic-job")["state"] == "queued"


def test_synthetic_teacher_to_review_manifest_train_and_receipt(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    options = ["compact", "standard"]
    for index in range(100):
        label = options[index % 2]
        request = f"Synthetic fixture case {index}"
        sample = {
            "task_types": ["context_budget"], "role": "context_budget",
                "input": {"request": request,
                          "features": {"current_tokens": (500 + index * 10) if label == "compact" else (6000 + index * 100)}},
            "allowed_options": options, "contract_version": "laya-decision-v1",
            "model_version": "synthetic-baseline", "group_id": f"synthetic-project-{index}",
            "provenance": {"source": "synthetic-fixture", "source_id": f"case-{index}"},
            "quality": {"status": "unreviewed"},
        }
        record = store.record(sample, capture_authorized=True)
        queued = store.enqueue_teacher(record["record_id"], "decision", capture_authorized=True)
        claimed = store.claim_teacher_job(queued["queue_id"], "fixture-teacher")
        proposal = {
            "schema_version": 1, "example_id": record["record_id"], "task": "decision",
            "input": {"request": request, "options": options,
                      "contract_version": "laya-decision-v1"},
            "raw_output": None,
            "ideal_output": {"selected": label, "abstain": False},
            "label": {"selected": label, "abstain": False},
            "reason": "Fixture-only legal label; not production evidence.", "confidence": 0.75,
            "teacher": {"model": "synthetic-teacher", "revision": "fixture-v1"}, "evidence": [],
        }
        result = store.submit_teacher_response(queued["queue_id"], "fixture-teacher",
                                               claimed["revision"], proposal)
        assert result["status"] == "verified"
        store.transition(record["record_id"], "approved", {
            "reviewer": "fixture-reviewer", "reason": "synthetic acceptance only", "label": label,
        })

    manifest = store.build_manifest(task_type="context_budget")
    artifact_path = tmp_path / "candidate.json"
    report_path = tmp_path / "training-report.json"

    def decision_worker(job):
        artifact, report = train_manifest(manifest, role="context_budget", seed=17)
        artifact_sha = write_artifact(artifact_path, artifact)
        report["artifact_sha256"] = artifact_sha
        write_report(report_path, report)
        return {"artifact": str(artifact_path), "artifact_sha256": artifact_sha,
                "report": str(report_path), "qualification": report["qualification"]}

    orchestrator = TrainingOrchestrator(store)
    orchestrator.register("decision_classical", decision_worker)
    orchestrator.enqueue("synthetic-e2e", {
        "trainer": "decision_classical", "role": "context_budget", "seed": 17,
    }, manifest["sha256"])
    receipt = orchestrator.run("synthetic-e2e")
    loaded = LinearDecisionModel.load(artifact_path)
    assert loaded.predict({"current_tokens": 500, "request_class": "code"}, loaded.options).suggestion == "compact"
    assert receipt["state"] == "complete"
    assert receipt["qualification"] == "training_only_not_qualified"
    assert store.summary()["by_stage"]["approved"] == 100


def test_running_job_is_rejected_before_resource_admission(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    admitted = []
    job_id = "already-running"
    orchestrator.enqueue(job_id, {"trainer": "worker", "role": "fixture"}, "d" * 64)

    def worker(_job):
        with pytest.raises(ValueError, match="already running"):
            orchestrator.run(
                job_id,
                admit=lambda _recipe: admitted.append("nested") or True,
            )
        return {"nested_run_rejected": True}

    orchestrator.register("worker", worker)
    result = orchestrator.run(job_id, admit=lambda _recipe: admitted.append("outer") or True)

    assert result["nested_run_rejected"] is True
    assert admitted == ["outer"]
