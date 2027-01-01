import copy
import hashlib
import json

import pytest

from local_ai_hub.classical_decisions import LinearDecisionModel
from local_ai_hub.training_teacher_worker import TeacherQueueWorker
from tools.model_training.train_decision_classical import train_manifest


from tools.model_training.synthetic_decision_benchmark import synthetic_manifest as _synthetic_manifest


def _resign(manifest):
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    manifest["sha256"] = hashlib.sha256(json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()


@pytest.mark.parametrize("role", ["redundant_step", "model_route"])
def test_synthetic_role_uses_registered_options(tmp_path, role):
    from local_ai_hub.laya_decisions import allowed_decision_options

    manifest = _synthetic_manifest(tmp_path, role=role)
    assert manifest["task_type"] == role
    options = allowed_decision_options(role)
    assert all(set(row["sample"]["allowed_options"]) == options for row in manifest["examples"])
    artifact, report = train_manifest(manifest, role=role)
    assert set(artifact["options"]) == options
    assert report["activation"] == "not_performed"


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


def test_direct_decision_label_requires_explicit_human_approval(tmp_path):
    from tools.model_training.train_decision_classical import _approved_decision_label

    row = _synthetic_manifest(tmp_path)["examples"][0]
    sample = row["sample"]
    approval = {
        "stage": "approved", "reviewer": "fixture reviewer", "reason": "fixture review",
        "label": sample["allowed_options"][0],
    }
    args = (approval, row, sample, sample["input"]["features"], sample["allowed_options"], "context_budget")
    with pytest.raises(ValueError, match="explicit human approval"):
        _approved_decision_label(*args)

    approval["human_approved"] = True
    assert _approved_decision_label(*args) == approval["label"]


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
