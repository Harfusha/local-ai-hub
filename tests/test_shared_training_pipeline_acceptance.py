from __future__ import annotations

import json
import hashlib

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_teacher_worker import TeacherQueueWorker
from local_ai_hub.teacher_adjudication import adjudicate_review
from local_ai_hub.teacher_review_queue import prepare_review, review_status, run_review
from tools.model_training import pipeline_cli

main = pipeline_cli.main


def _sample(index: int) -> dict[str, object]:
    label = "compact" if index % 2 == 0 else "standard"
    tokens = 500 + index * 10 if label == "compact" else 6000 + index * 100
    return {
        "task_types": ["context_budget"],
        "role": "context_budget",
        "input": {"features": {"current_tokens": tokens}},
        "allowed_options": ["compact", "standard"],
        "contract_version": "laya-decision-v1",
        "model_version": "synthetic-baseline-v1",
        "group_id": f"synthetic-project-{index}",
        "provenance": {"source": "synthetic-fixture", "source_id": f"fixture-{index}"},
        "quality": {"status": "unreviewed"},
    }


def test_synthetic_teacher_review_manifest_and_cpu_train_acceptance(tmp_path, capsys, monkeypatch):
    model_store = tmp_path / "model_store"
    model_store.mkdir()
    run_decision_training = pipeline_cli._run_decision_training

    def train_in_temporary_store(store, state_dir, **kwargs):
        return run_decision_training(store, state_dir, model_store_root=model_store, **kwargs)

    monkeypatch.setattr(pipeline_cli, "_run_decision_training", train_in_temporary_store)
    store = ModelPipelineStore(tmp_path / "model_training" / "pipeline.sqlite3")
    records = []
    for index in range(100):
        inserted = store.record(_sample(index), capture_authorized=True)
        records.append(inserted["record_id"])
        if index != 0:
            label = "compact" if index % 2 == 0 else "standard"
            store.transition(inserted["record_id"], "normalized", {"fixture": "synthetic-v1"})
            store.transition(inserted["record_id"], "candidate", {"fixture": "synthetic-v1"})
            store.transition(inserted["record_id"], "approved", {
                "reviewer": "synthetic-reviewer",
                "reason": "synthetic pipeline acceptance fixture",
                "human_approved": True,
                "decision": "human_approved",
                "label": label,
            })

    queued = store.enqueue_teacher(records[0], "decision", capture_authorized=True)

    def synthetic_teacher(_task, _payload):
        return {
            "ideal_output": "compact",
            "label": {"selected": "compact", "abstain": False},
            "reason": "Synthetic teacher proposal; requires human review.",
            "confidence": 0.9,
            "evidence": [],
        }

    worker = TeacherQueueWorker(
        store, "synthetic-teacher-worker", synthetic_teacher,
        model_id="synthetic-teacher", model_revision="fixture-v1",
        admit=lambda _task: True,
    )
    result = worker.run_one(queued["queue_id"])
    assert result["status"] == "verified"
    assert store.get_record(records[0], retrieval_authorized=True)["stage"] == "candidate"

    before_review = store.build_manifest(task_type="context_budget")
    assert records[0] not in {row["record_id"] for row in before_review["examples"]}

    review = prepare_review(store, queued["queue_id"], "synthetic-reviewer-model", "fixture-v2")
    assert run_review(store, review, synthetic_teacher)["status"] == "agreement"
    reviewed = review_status(store, queued["queue_id"])[0]
    adjudicate_review(
        store, queued["queue_id"], "synthetic-reviewer-model", "fixture-v2", review["primary_sha256"],
        expected_revision=reviewed["revision"], decision="primary", reviewer="synthetic-reviewer",
        reason="Human reviewed synthetic teacher proposal", human_confirmed=True,
    )
    manifest = store.build_manifest(task_type="context_budget")
    assert records[0] in {row["record_id"] for row in manifest["examples"]}

    # The first approval arrived after the later captures.
    code = main([
        "--state-dir", str(tmp_path), "train-decision",
        "--task-type", "context_budget", "--job-id", "synthetic-forward", "--seed", "17",
    ])
    failure = json.loads(capsys.readouterr().out)
    assert code == 2 and "labels unavailable" in failure["error"]

    code = main([
        "--state-dir", str(tmp_path), "train-decision",
        "--task-type", "context_budget", "--job-id", "synthetic-e2e", "--seed", "17",
        "--split-policy", "hash",
    ])
    output = json.loads(capsys.readouterr().out)
    assert code == 0, output
    assert output["state"] == "complete"
    assert output["qualification"] == "training_only_not_qualified"
    assert output["manifest_sha256"] == manifest["sha256"]
    assert (model_store / output["artifact"]).is_file()
    assert (tmp_path / output["report"]).is_file()

    first_artifact_sha256 = hashlib.sha256((model_store / output["artifact"]).read_bytes()).hexdigest()
    replay_code = main([
        "--state-dir", str(tmp_path), "train-decision",
        "--task-type", "context_budget", "--job-id", "synthetic-e2e-replay", "--seed", "17",
        "--split-policy", "hash",
    ])
    replay = json.loads(capsys.readouterr().out)
    assert replay_code == 0, replay
    assert replay["manifest_sha256"] == output["manifest_sha256"]
    assert hashlib.sha256((model_store / replay["artifact"]).read_bytes()).hexdigest() == first_artifact_sha256
