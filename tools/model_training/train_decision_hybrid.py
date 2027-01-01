"""Train a typed plus TF-IDF CPU Decision candidate on authorized text."""
from local_ai_hub.hybrid_decisions import FORMAT, hybrid_features
from local_ai_hub.tfidf_decisions import terms
from .train_decision_classical import (
    _FORMAT, _calibration_metrics, _canonical, _dev_thresholds, _fit,
    _grouped_regularization, _metrics, _sha256, _validated_rows,
)
from .train_decision_tfidf import _fit_idf


def _fold(fit, held):
    idf = _fit_idf(row["text"] for row in fit)
    def transform(rows):
        return [{**row, "features": hybrid_features(row["typed"], row["text"], idf)} for row in rows]
    return transform(fit), transform(held)


def train(manifest, role, seed=17, *, evaluate_test=True, teacher_quality=None):
    if type(seed) is not int or seed < 0:
        raise ValueError("seed must be non-negative")
    from .decision_training_admission import decision_training_admission
    data_class = decision_training_admission(manifest, role, teacher_quality)
    from tools.model_training.teacher_evidence_identity import teacher_evidence_identity
    teacher_evidence = teacher_evidence_identity(teacher_quality, data_class)
    rows, options, digest = _validated_rows(manifest, role)
    seen = {}
    for row, example in zip(rows, manifest["examples"], strict=True):
        text = example["sample"]["input"].get("text")
        identity = tuple(terms(text))
        if seen.setdefault(identity, row["split"]) != row["split"]:
            raise ValueError("identical normalized text crosses dataset splits")
        row["text"], row["typed"] = text, row["features"]
    idf = _fit_idf(row["text"] for row in rows if row["split"] == "train")
    if not idf:
        raise ValueError("training text has no vocabulary")
    splits = {name: [{**row, "features": hybrid_features(row["typed"], row["text"], idf)}
                     for row in rows if row["split"] == name] for name in ("train", "dev", "test")}
    l2, grouped = _grouped_regularization(splits["train"], options, seed, fold_transform=_fold)
    weighting = grouped.get("selected_class_weighting", "inverse_frequency")
    rate = grouped.get("selected_learning_rate", 0.15)
    bias, weights = _fit([row for row in splits["train"] if row["label"] is not None], options,
                         seed=seed, l2=l2, learning_rate=rate, class_weighting=weighting)
    temperature, minimum, dev = _dev_thresholds(splits["dev"], bias, weights, options)
    linear = {"format": _FORMAT, "role": role, "options": options, "bias": bias, "weights": weights,
              "temperature": temperature, "min_probability": minimum, "min_margin": dev["min_margin"]}
    artifact = {"format": FORMAT, "linear": linear, "idf": idf}
    report = {"schema_version": 1, "data_class": data_class, "teacher_evidence_identity": teacher_evidence, "role": role, "dataset_manifest_sha256": digest,
              "recipe": {"algorithm": "typed-tfidf-sparse-multinomial-logistic-sgd",
                         "vocabulary_limit": 1024, "typed_transform": "signed-log1p-clipped",
                         "epochs": 400, "learning_rate": rate, "l2": l2, "class_weighting": weighting},
              "grouped_validation": grouped, "seed": seed,
              "split_counts": {key: len(value) for key, value in splits.items()},
              "group_counts": {key: len({row["group_id"] for row in value}) for key, value in splits.items()},
              "dev_tuning": {"temperature": temperature, **dev},
              "test": _metrics(splits["test"], bias, weights, options, temperature, minimum, dev["min_margin"])
                      if evaluate_test else None,
              "test_calibration": _calibration_metrics(splits["test"], bias, weights, options, temperature)
                                  if evaluate_test else None,
              "artifact_sha256": _sha256(_canonical(artifact)),
              "qualification": "training_only_not_qualified", "activation": "not_performed"}
    return artifact, report
