import pytest

from tools.model_training.teacher_evidence_identity import (
    teacher_evidence_identity, validate_teacher_evidence_identity,
)


def quality():
    return {"teacher_model": "local/teacher:revision", "teacher_revision": "a" * 40,
            "gold_sha256": "1" * 64, "policy_sha256": "2" * 64,
            "evaluation_sha256": "3" * 64, "review_sha256": "4" * 64,
            "database_path": "private/path", "gold_path": "private/gold"}


def test_reviewed_identity_excludes_local_paths_and_is_strict():
    identity = teacher_evidence_identity(quality(), "operator-reviewed-local")
    assert "database_path" not in identity and "gold_path" not in identity
    assert validate_teacher_evidence_identity(identity, "operator-reviewed-local") == identity
    for key, value in (("review_sha256", "bad"), ("teacher_model", "C:/private/model"),
                       ("teacher_revision", "../private")):
        with pytest.raises(ValueError):
            validate_teacher_evidence_identity({**identity, key: value}, "operator-reviewed-local")
    with pytest.raises(ValueError):
        validate_teacher_evidence_identity({**identity, "private_path": "x"}, "operator-reviewed-local")


def test_synthetic_identity_never_claims_review():
    assert teacher_evidence_identity(None, "synthetic-fixture") is None
    with pytest.raises(ValueError):
        validate_teacher_evidence_identity({"schema": "fake"}, "synthetic-fixture")
    with pytest.raises(ValueError):
        teacher_evidence_identity(None, "operator-reviewed-local")
    with pytest.raises(ValueError):
        teacher_evidence_identity(quality(), "unknown")
