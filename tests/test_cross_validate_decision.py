import pytest

from tools.model_training.cross_validate_decision import _folds, cross_validate
from tools.model_training import train_decision_classical as trainer
from tools.model_training.train_decision_classical import _linked_training_groups
from tools.model_training.structured_decision_fixture import structured_manifest


def test_folds_keep_group_and_near_duplicate_together():
    rows = [{"split": "train", "group_id": group} for group in ("a", "a", "b", "c", "d")]
    rows.append({"split": "test", "group_id": "held-out"})
    source = [{"sample": {"input": {"features": {"value": value}}}}
              for value in (1, 2, 1, 3, 4, 5)]
    folds = _folds(source, rows, 2, 17)
    assert folds == _folds(source, rows, 2, 17)
    assert any({0, 1, 2} <= set(fold) for fold in folds)
    assert sorted(index for fold in folds for index in fold) == list(range(5))
    with pytest.raises(ValueError):
        _folds(source, rows, 4, 17)


def test_parameter_selection_links_transitive_near_duplicates():
    rows = [{"group_id": group, "near_feature_sha256": identity}
            for group, identity in (("a", "x"), ("b", "x"), ("b", "y"), ("c", "y"), ("d", "z"))]
    linked = _linked_training_groups(rows)
    assert linked["a"] == linked["b"] == linked["c"]
    assert linked["d"] != linked["a"]


def test_parameter_selection_never_separates_linked_groups(monkeypatch):
    rows = [{"split": "train", "group_id": str(i), "near_feature_sha256": str(i // 2),
             "label": "a" if i % 2 else "b", "features": {"index": i}} for i in range(8)]
    held_groups = []

    def transform(fit, held):
        held_groups.append({row["group_id"] for row in held})
        return fit, held

    monkeypatch.setattr(trainer, "_fit", lambda *args, **kwargs: ({}, {}))
    monkeypatch.setattr(trainer, "_predict", lambda *args: {"a": 0.5, "b": 0.5})
    trainer._grouped_regularization(rows, ["a", "b"], 17, fold_transform=transform)
    assert len(held_groups) == 3
    for i in range(0, 8, 2):
        assert any({str(i), str(i + 1)} <= fold for fold in held_groups)


def test_grouped_cv_runs_on_approved_synthetic_manifest(tmp_path):
    manifest = structured_manifest(tmp_path)
    report = cross_validate(manifest, "context_budget", folds=3, epochs=3)
    assert report == cross_validate(manifest, "context_budget", folds=3, epochs=3)
    assert len(report["folds"]) == 3
    assert sum(fold["validation_count"] for fold in report["folds"]) == sum(
        row["split"] == "train" for row in manifest["examples"])
    assert report["scope"] == "train_only_uncalibrated_forced_choice"
    assert report["activation"] == "not_performed"
