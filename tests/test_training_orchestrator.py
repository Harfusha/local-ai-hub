from __future__ import annotations

import pytest

from local_ai_hub.classical_decisions import LinearDecisionModel
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.teacher_adjudication import adjudicate_review
from local_ai_hub.teacher_review_queue import prepare_review, review_status, run_review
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
        completed = orchestrator.run(job_id, admit=lambda _recipe: True)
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
    with pytest.raises(ValueError, match="explicit resource admission callback is required"):
        orchestrator.run("nomic-job")
    assert store.get_job("nomic-job")["state"] == "queued"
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
        review = prepare_review(store, queued["queue_id"], "synthetic-reviewer", "fixture-r2")
        assert run_review(store, review, lambda _task, _prompt: proposal)["status"] == "agreement"
        revision = review_status(store, queued["queue_id"])[0]["revision"]
        approved = adjudicate_review(
            store, queued["queue_id"], "synthetic-reviewer", "fixture-r2", review["primary_sha256"],
            expected_revision=revision, decision="primary", reviewer="fixture-reviewer",
            reason="synthetic acceptance only", human_confirmed=True,
        )
        assert approved["stage"] == "approved"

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
    receipt = orchestrator.run("synthetic-e2e", admit=lambda _recipe: True)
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


def test_running_trainer_can_persist_pause_checkpoint_and_resume(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    recipe = {"trainer": "worker", "role": "fixture"}
    orchestrator.enqueue("checkpoint-job", recipe, "e" * 64)
    seen = []

    def worker(job):
        seen.append(dict(job["checkpoint"]))
        if not job["checkpoint"]:
            saved = job["checkpoint_writer"](
                {"step": 7, "weights_ref": "fixture-checkpoint"},
                expected_revision=job["revision"],
            )
            assert saved["state"] == "running"
            assert saved["checkpoint_acknowledged"] is True
            return {"should_not_replace_checkpoint": True}
        return {"result": "resumed", "from_step": job["checkpoint"]["step"]}

    orchestrator.register("worker", worker)
    paused = orchestrator.run("checkpoint-job", admit=lambda _recipe: True)
    assert paused["state"] == "paused"
    assert paused["step"] == 7
    persisted = store.get_job("checkpoint-job")
    assert persisted["state"] == "paused"
    assert persisted["checkpoint"] == {"step": 7, "weights_ref": "fixture-checkpoint"}

    resumed = orchestrator.resume("checkpoint-job", expected_revision=persisted["revision"])
    assert resumed["state"] == "queued"
    completed = orchestrator.run("checkpoint-job", admit=lambda _recipe: True)
    assert completed["state"] == "complete"
    assert completed["result"] == "resumed"
    assert completed["from_step"] == 7
    assert seen == [{}, {"step": 7, "weights_ref": "fixture-checkpoint"}]


def test_checkpoint_refuses_stale_revision_without_overwriting_concurrent_pause(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    recipe = {"trainer": "worker", "role": "fixture"}
    orchestrator.enqueue("stale-checkpoint-job", recipe, "f" * 64)

    def worker(job):
        concurrent_revision = store.save_job(
            "stale-checkpoint-job", recipe, "f" * 64, "paused",
            {"step": 4, "source": "concurrent-owner"},
            expected_revision=job["revision"],
        )
        with pytest.raises(ValueError, match="revision changed"):
            job["checkpoint_writer"](
                {"step": 5}, expected_revision=job["revision"]
            )
        assert store.get_job("stale-checkpoint-job")["revision"] == concurrent_revision
        return {"late_result": True}

    orchestrator.register("worker", worker)
    result = orchestrator.run("stale-checkpoint-job", admit=lambda _recipe: True)

    current = store.get_job("stale-checkpoint-job")
    assert current["state"] == "paused"
    assert current["checkpoint"] == {"step": 4, "source": "concurrent-owner"}
    assert result["state"] == "paused"


def test_trainer_failure_preserves_last_good_pause_checkpoint(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    recipe = {"trainer": "worker", "role": "fixture"}
    orchestrator.enqueue("failure-checkpoint-job", recipe, "1" * 64)
    calls = []

    def worker(job):
        calls.append(dict(job["checkpoint"]))
        if len(calls) == 1:
            job["checkpoint_writer"](
                {"step": 9, "artifact": "last-good"},
                expected_revision=job["revision"],
            )
            raise RuntimeError("fixture failure after checkpoint")
        return {"resumed_from": job["checkpoint"]["step"]}

    orchestrator.register("worker", worker)
    with pytest.raises(RuntimeError, match="fixture failure"):
        orchestrator.run("failure-checkpoint-job", admit=lambda _recipe: True)

    failed = store.get_job("failure-checkpoint-job")
    assert failed["state"] == "failed"
    assert failed["checkpoint"] == {"step": 9, "artifact": "last-good"}

    failed = store.get_job("failure-checkpoint-job")
    assert orchestrator.resume("failure-checkpoint-job", expected_revision=failed["revision"])["state"] == "queued"
    resumed = orchestrator.run("failure-checkpoint-job", admit=lambda _recipe: True)
    assert resumed["state"] == "complete"
    assert resumed["resumed_from"] == 9
    assert calls == [{}, {"step": 9, "artifact": "last-good"}]


def test_training_job_receipt_preserves_authoritative_identity_across_pause_and_resume(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    job_id = "authority-envelope"
    recipe = {"trainer": "worker", "role": "fixture"}
    manifest = "2" * 64
    pause_metadata = {"step": 7, "state": "complete", "job_id": "worker-local-id",
                      "revision": 900, "reused": True, "artifact": "fixture-checkpoint"}
    complete_metadata = {"step": 8, "state": "paused", "job_id": "worker-local-id",
                         "revision": 901, "reused": True, "result": "fixture-only"}

    def worker(job):
        assert job["job_id"] == job_id
        assert job["recipe"] == recipe
        assert job["manifest_sha256"] == manifest
        if not job["checkpoint"]:
            saved = job["checkpoint_writer"](pause_metadata, expected_revision=job["revision"])
            assert saved["checkpoint"] == pause_metadata
            assert saved["checkpoint_acknowledged"] is True
            return {"uncommitted_result": True}
        assert job["checkpoint"] == pause_metadata
        return complete_metadata

    orchestrator.register("worker", worker)
    orchestrator.enqueue(job_id, recipe, manifest)
    paused = orchestrator.run(job_id, admit=lambda _recipe: True)
    persisted = store.get_job(job_id)
    assert persisted["checkpoint"] == pause_metadata
    assert (paused["job_id"], paused["state"], paused["revision"], paused["reused"]) == (
        job_id, "paused", persisted["revision"], False,
    )
    assert paused["step"] == 7 and paused["artifact"] == "fixture-checkpoint"
    assert "uncommitted_result" not in paused

    orchestrator.resume(job_id, expected_revision=persisted["revision"])
    completed = orchestrator.run(job_id, admit=lambda _recipe: True)
    persisted = store.get_job(job_id)
    assert persisted["checkpoint"] == complete_metadata
    assert (completed["job_id"], completed["state"], completed["revision"], completed["reused"]) == (
        job_id, "complete", persisted["revision"], False,
    )
    assert completed["step"] == 8 and completed["result"] == "fixture-only"

    replay = orchestrator.run(job_id)
    assert (replay["job_id"], replay["state"], replay["revision"], replay["reused"]) == (
        job_id, "complete", persisted["revision"], True,
    )
    assert replay["step"] == 8 and replay["result"] == "fixture-only"
    assert store.get_job(job_id) == persisted


def test_queued_pause_resume_and_cancel_are_revision_fenced_and_resume_does_not_run(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    recipe = {"trainer": "worker", "role": "fixture"}
    orchestrator.enqueue("control-job", recipe, "3" * 64)
    calls = []
    orchestrator.register("worker", lambda _job: calls.append("run") or {"done": True})

    paused = orchestrator.request_control("control-job", "pause", expected_revision=1)
    assert (paused["state"], paused["revision"]) == ("paused", 2)
    with pytest.raises(ValueError, match="resume must requeue"):
        orchestrator.run("control-job")

    resumed = orchestrator.resume("control-job", expected_revision=2)
    assert (resumed["state"], resumed["revision"], calls) == ("queued", 3, [])
    with pytest.raises(ValueError, match="revision changed"):
        orchestrator.request_control("control-job", "cancel", expected_revision=2)
    cancelled = orchestrator.request_control("control-job", "cancel", expected_revision=3)
    assert (cancelled["state"], cancelled["revision"], calls) == ("cancelled", 4, [])


def test_running_pause_is_persisted_until_checkpoint_and_worker_return(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    recipe = {"trainer": "worker", "role": "fixture"}
    orchestrator.enqueue("pause-request-job", recipe, "4" * 64)
    observed = []

    def worker(job):
        request = orchestrator.request_control("pause-request-job", "pause", expected_revision=job["revision"])
        during = store.get_job("pause-request-job")
        assert during["state"] == "running"
        assert during["control_request"] == "pause"
        status = job["control_status"]()
        assert status["revision"] == request["revision"]
        assert status["control_request"] == "pause"
        checkpoint = {"step": 5}
        ack = job["checkpoint_writer"](checkpoint, expected_revision=status["revision"])
        observed.append(ack)
        still_running = store.get_job("pause-request-job")
        assert still_running["state"] == "running"
        assert still_running["checkpoint_acknowledged"] is True
        return checkpoint

    orchestrator.register("worker", worker)
    result = orchestrator.run("pause-request-job", admit=lambda _recipe: True)
    assert result["state"] == "paused"
    assert result["step"] == 5
    assert observed[0]["control_request"] == "pause"
    assert store.get_job("pause-request-job")["state"] == "paused"


def test_running_cancel_waits_for_worker_return_and_replay_is_safe(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    recipe = {"trainer": "worker", "role": "fixture"}
    orchestrator.enqueue("cancel-request-job", recipe, "5" * 64)
    observed = []

    def worker(job):
        pause = orchestrator.request_control("cancel-request-job", "pause", expected_revision=job["revision"])
        ack = job["checkpoint_writer"]({"step": 6}, expected_revision=pause["revision"])
        request = orchestrator.request_control("cancel-request-job", "cancel", expected_revision=ack["revision"])
        replay = orchestrator.request_control("cancel-request-job", "cancel", expected_revision=request["revision"])
        assert replay["reused"] is True
        running = store.get_job("cancel-request-job")
        assert running["state"] == "running"
        assert running["control_request"] == "cancel"
        assert running["checkpoint_acknowledged"] is True
        observed.append(job["control_status"]())
        return {"step": 8}

    orchestrator.register("worker", worker)
    result = orchestrator.run("cancel-request-job", admit=lambda _recipe: True)
    assert observed[0]["control_request"] == "cancel"
    assert result["state"] == "cancelled"
    assert result["step"] == 6
    assert store.get_job("cancel-request-job")["state"] == "cancelled"

 
 
def test_paused_result_keeps_authoritative_job_envelope(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    job_id = "authority-job"
    recipe = {"trainer": "worker", "role": "fixture"}
    orchestrator.enqueue(job_id, recipe, "6" * 64)

    def worker(job):
        request = orchestrator.request_control(job_id, "pause", expected_revision=job["revision"])
        job["checkpoint_writer"]({"step": 5}, expected_revision=request["revision"])
        return {"job_id": "forged", "state": "complete", "revision": 999,
                "reused": True, "step": 999}

    orchestrator.register("worker", worker)
    result = orchestrator.run(job_id, admit=lambda _recipe: True)
    persisted = store.get_job(job_id)

    assert persisted["state"] == "paused"
    assert result["job_id"] == job_id
    assert result["state"] == persisted["state"]
    assert result["revision"] == persisted["revision"]
    assert result["reused"] is False
    assert result["step"] == 5
