import copy
import hashlib
import json

import pytest

from local_ai_hub.classical_decisions import LinearDecisionModel
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.teacher_adjudication import adjudicate_review
from local_ai_hub.teacher_review_queue import prepare_review, review_status, run_review
from local_ai_hub.training_teacher_worker import TeacherQueueWorker
from tools.model_training.train_decision_classical import train_manifest


def _synthetic_manifest(tmp_path, *, include_text=False):
    store = ModelPipelineStore(tmp_path / "synthetic.sqlite3")
    for index in range(48):
        group = hashlib.sha256(f"synthetic-repo-{index}".encode()).hexdigest()
        selected = None if index % 5 == 0 else ("compact" if index % 2 else "standard")
        sample = {
            "task_types": ["context_budget"], "role": "context_budget",
            "contract_version": "decision-fixture-v1", "group_id": group,
            "provenance": {"source": "synthetic-fixture", "repository_sha256": group},
            "allowed_options": ["compact", "standard"],
            "input": {"features": {"tokens": 500 + index * 10,
                                    "pressure": "uncertain" if selected is None else selected}},
        }
        if include_text:
            sample["input"]["text"] = f"synthetic {selected or 'uncertain'} entry{index}"
        record = store.record(sample, capture_authorized=True)
        queue = store.enqueue_teacher(record["record_id"], "decision", capture_authorized=True)

        def generate(_task, _prompt):
            return {"ideal_output": selected, "label": {"selected": selected, "abstain": selected is None},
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
    return store.build_manifest(task_type="context_budget")


def _resign(manifest):
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    manifest["sha256"] = hashlib.sha256(json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()


def test_reviewed_decisions_train_without_activation(tmp_path):
    manifest = _synthetic_manifest(tmp_path)
    artifact, report = train_manifest(manifest, role="context_budget")
    assert report["activation"] == "not_performed"
    assert report["test"]["abstention_examples"] > 0
    assert report["test"]["false_acceptance"] >= 0
    assert LinearDecisionModel(artifact).role == "context_budget"
    assert train_manifest(manifest, role="context_budget") == (artifact, report)


def test_resealed_changed_proposal_is_rejected(tmp_path):
    manifest = copy.deepcopy(_synthetic_manifest(tmp_path))
    approval = manifest["examples"][0]["events"][-1]
    approval["approved_proposal"]["reason"] = "Changed after review."
    _resign(manifest)
    with pytest.raises(ValueError, match="review receipt"):
        train_manifest(manifest, role="context_budget")


def test_text_decision_teacher_and_training_bind_same_input(tmp_path):
    from tools.model_training.train_decision_classical import _approved_decision_label, _canonical, _sha256

    manifest = _synthetic_manifest(tmp_path)
    row = manifest["examples"][0]
    sample = copy.deepcopy(row["sample"])
    approval = copy.deepcopy(row["events"][-1])
    sample["input"]["text"] = "Synthetic request about repository context."
    expected = TeacherQueueWorker._captured_input("decision", sample)
    assert json.loads(expected["request"])["text"] == sample["input"]["text"]
    approval["approved_proposal"]["input"] = expected
    index = 0 if approval["decision"] == "primary" else 1
    approval["review_receipt"]["proposal_sha256"][index] = _sha256(_canonical(approval["approved_proposal"]))
    args = (approval, row, sample, sample["input"]["features"], sample["allowed_options"], "context_budget")
    assert _approved_decision_label(*args) == approval["approved_proposal"]["label"]["selected"]
    sample["input"]["text"] = "Different synthetic request."
    with pytest.raises(ValueError, match="does not match captured input"):
        _approved_decision_label(*args)
