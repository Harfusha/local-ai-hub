import hashlib
import json

import pytest

from tools.model_training.decision_training_admission import decision_training_admission
from tools.model_training.train_decision_classical import train_manifest
from tools.model_training.train_decision_hybrid import train as train_hybrid
from tools.model_training.train_decision_mlp import train as train_mlp
from tools.model_training.train_decision_stumps import train as train_stumps
from tools.model_training.train_decision_tfidf import train as train_tfidf
from tools.model_training.train_selected_decision import train_selected


def manifest(*sources):
    value = {"schema_version": 1, "task_type": "context_budget", "examples": [
        {"sample": {"provenance": {"source": source}}} for source in sources
    ]}
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return {**value, "sha256": hashlib.sha256(raw).hexdigest()}


@pytest.mark.parametrize("train", [train_manifest, train_tfidf, train_stumps, train_mlp, train_hybrid])
def test_direct_trainers_reject_unreviewed_local_data(train):
    value = manifest("authorized-local")
    with pytest.raises(ValueError, match="pinned teacher quality"):
        train(value, role="context_budget")


def test_selected_rejects_before_creating_output(tmp_path):
    output = tmp_path / "candidate"
    with pytest.raises(ValueError, match="pinned teacher quality"):
        train_selected(manifest("authorized-local"), "context_budget", {}, output)
    assert not output.exists()


def test_fixture_class_and_mixed_provenance():
    value = manifest("synthetic-fixture")
    assert decision_training_admission(value, "context_budget") == "synthetic-fixture"
    with pytest.raises(ValueError, match="mixed"):
        decision_training_admission(manifest("synthetic-fixture", "authorized-local"), "context_budget")
    with pytest.raises(ValueError, match="unsupported synthetic"):
        decision_training_admission(manifest("synthetic-unknown"), "context_budget")
    value["examples"][0]["sample"]["provenance"]["source"] = "authorized-local"
    with pytest.raises(ValueError, match="seal"):
        decision_training_admission(value, "context_budget")


def test_real_review_delegated_with_exact_manifest_and_quality(monkeypatch):
    from tools.model_training import shared_training_service

    calls = []
    monkeypatch.setattr(shared_training_service, "_require_teacher_quality",
                        lambda envelope, approved, **kwargs: calls.append((envelope, approved, kwargs)))
    value = manifest("authorized-local")
    quality = {"pinned": "evidence"}
    assert decision_training_admission(value, "context_budget", quality) == "operator-reviewed-local"
    assert calls == [({"training": {"data_class": "operator-reviewed-local", "teacher_quality": quality}},
                      value, {"task": "decision"})]
