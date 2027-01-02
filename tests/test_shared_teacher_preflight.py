"""Synthetic-only tests for reviewed preprocessing teacher evidence preflight."""

import hashlib
import json

import pytest

from tools.model_training.shared_training_service import _require_teacher_quality
from tools.model_training import evaluate_teacher_holdout as evaluator


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def fixture(tmp_path):
    gold = tmp_path / "gold.json"
    policy = tmp_path / "policy.json"
    database = tmp_path / "fixture.sqlite3"
    gold.write_bytes(canonical([{"fixture": True}]))
    policy.write_bytes(canonical({"data_class": "operator-reviewed-local", "task": "preprocessing"}))
    database.touch()
    evaluation = {"manifest_sha256": "fixture-manifest", "counts": {"correct": 1}}
    quality = {"database_path": str(database), "gold_path": str(gold), "gold_sha256": sha(gold.read_bytes()),
               "policy_path": str(policy), "policy_sha256": sha(policy.read_bytes()),
               "teacher_model": "fixture", "teacher_revision": "r1", "evaluation_sha256": sha(canonical(evaluation))}
    review = tmp_path / "review.json"
    review.write_bytes(canonical({"schema": "teacher-training-review-v1", "decision": "approved",
        "task": "preprocessing", "manifest_sha256": "fixture-approved", "gold_sha256": quality["gold_sha256"],
        "policy_sha256": quality["policy_sha256"], "evaluation_sha256": quality["evaluation_sha256"],
        "teacher": {"model": "fixture", "revision": "r1"}, "reviewer": "fixture-reviewer",
        "reviewed_at": "2026-01-01T00:00:00Z"}))
    quality.update(review_path=str(review), review_sha256=sha(review.read_bytes()))
    return {"training": {"data_class": "operator-reviewed-local", "teacher_quality": quality}}, evaluation


def test_synthetic_path_needs_no_teacher_inputs():
    _require_teacher_quality({"training": {"data_class": "synthetic-fixture"}}, {})


def test_reviewed_requires_exact_recomputed_evidence(tmp_path, monkeypatch):
    manifest, evaluation = fixture(tmp_path)
    approved = {"sha256": "fixture-approved"}
    calls = []

    def assess(database, actual, gold, **kwargs):
        calls.append((database, actual, gold, kwargs))
        return {"status": "review_required", "data_class": "operator-reviewed-local", "evaluation": evaluation}

    monkeypatch.setattr(evaluator, "evaluate_teacher_training_admission", assess)
    _require_teacher_quality(manifest, approved)
    assert calls[0][1] is approved
    assert calls[0][3]["teacher_model"] == "fixture"
    manifest["training"]["teacher_quality"]["evaluation_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="assessment"):
        _require_teacher_quality(manifest, approved)


def test_reviewed_rejects_missing_changed_or_rejected_evidence(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="requires pinned"):
        _require_teacher_quality({"training": {"data_class": "operator-reviewed-local"}}, {})
    manifest, evaluation = fixture(tmp_path)
    quality = manifest["training"]["teacher_quality"]
    monkeypatch.setattr(evaluator, "evaluate_teacher_training_admission", lambda *a, **k: {
        "status": "rejected", "data_class": "operator-reviewed-local", "evaluation": evaluation})
    with pytest.raises(ValueError, match="assessment"):
        _require_teacher_quality(manifest, {})
    from pathlib import Path
    Path(quality["gold_path"]).write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="gold identity"):
        _require_teacher_quality(manifest, {})
