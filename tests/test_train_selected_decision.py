import hashlib
import json

from test_decision_teacher_training import _synthetic_manifest
from tools.model_training import train_selected_decision as selected


def test_selects_on_dev_before_evaluating_only_winner(tmp_path, monkeypatch):
    manifest = _synthetic_manifest(tmp_path, include_text=True)
    calls = []
    typed, text = selected.train_manifest, selected.train_tfidf

    def train_typed(*args, **kwargs):
        calls.append(("typed", kwargs["evaluate_test"]))
        return typed(*args, **kwargs)

    def train_text(*args, **kwargs):
        calls.append(("text", kwargs["evaluate_test"]))
        return text(*args, **kwargs)

    monkeypatch.setattr(selected, "train_manifest", train_typed)
    monkeypatch.setattr(selected, "train_tfidf", train_text)
    output = tmp_path / "output"
    result = selected.train_selected(manifest, "context_budget",
        {"min_macro_f1": 0, "min_coverage": 0, "max_false_accept_rate": 1},
        output, include_tfidf=True)
    assert result["written"]
    assert calls[:2] == [("typed", False), ("text", False)]
    assert len(calls) == 3 and calls[2][1] is True
    report = json.loads((output / "training.json").read_bytes())
    assert report["test"] is not None
    assert report["qualification"] == "training_only_not_qualified"
    assert report["artifact_sha256"] == hashlib.sha256((output / "decision.json").read_bytes()).hexdigest()


def test_no_eligible_candidate_writes_no_artifact(tmp_path):
    manifest = _synthetic_manifest(tmp_path)
    result = selected.train_selected(manifest, "context_budget",
        {"min_macro_f1": 1, "min_coverage": 1, "max_false_accept_rate": 0,
         "max_p95_predict_ms": 1e-12}, tmp_path / "output")
    assert not result["written"]
    assert not (tmp_path / "output" / "decision.json").exists()
