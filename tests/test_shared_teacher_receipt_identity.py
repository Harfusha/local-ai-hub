import pytest

from tools.model_training.shared_training_service import _verify_teacher_receipt
from tools.model_training.teacher_evidence_identity import teacher_evidence_identity


def test_reviewed_receipt_must_match_authorized_quality():
    quality = {"teacher_model": "local/teacher", "teacher_revision": "a" * 40,
               "gold_sha256": "1" * 64, "policy_sha256": "2" * 64,
               "evaluation_sha256": "3" * 64, "review_sha256": "4" * 64}
    identity = teacher_evidence_identity(quality, "operator-reviewed-local")
    receipt = {"data_class": "operator-reviewed-local", "teacher_evidence_identity": identity}
    _verify_teacher_receipt(receipt, "operator-reviewed-local", quality)
    with pytest.raises(ValueError):
        _verify_teacher_receipt({**receipt, "teacher_evidence_identity": None}, "operator-reviewed-local", quality)
    with pytest.raises(ValueError, match="identity changed"):
        _verify_teacher_receipt(receipt, "operator-reviewed-local", {**quality, "review_sha256": "5" * 64})
    with pytest.raises(ValueError, match="identity changed"):
        _verify_teacher_receipt({**receipt, "data_class": "synthetic-fixture"}, "operator-reviewed-local", quality)


def test_legacy_synthetic_receipt_cannot_claim_review():
    _verify_teacher_receipt({}, "synthetic-fixture", None)
    with pytest.raises(ValueError):
        _verify_teacher_receipt({"teacher_evidence_identity": {"schema": "fake"}}, "synthetic-fixture", None)
    with pytest.raises(ValueError):
        _verify_teacher_receipt({}, "operator-reviewed-local", None)
