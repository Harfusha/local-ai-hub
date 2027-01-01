"""Train a bounded CPU gradient-boosted stump candidate on approved rows."""
from collections import Counter

from local_ai_hub.stump_decisions import FORMAT, MAX_STUMPS, stump_features
from .train_decision_classical import (
    _FORMAT, _calibration_metrics, _canonical, _dev_thresholds, _legal_options,
    _metrics, _sha256, _softmax, _validated_rows,
)


class StumpCandidateUnavailable(ValueError):
    """Training rows cannot support a stump candidate."""


def _fit_stumps(rows, options):
    labelled = [row for row in rows if row["label"] is not None]
    frequency = Counter(feature for row in labelled for feature in row["features"])
    candidates = []
    for feature in sorted(frequency, key=lambda key: (-frequency[key], key))[:64]:
        values = sorted({row["features"].get(feature, 0.0) for row in labelled})
        thresholds = values[:-1]
        if len(thresholds) > 8:
            thresholds = [thresholds[i * (len(thresholds) - 1) // 7] for i in range(8)]
        for threshold in thresholds:
            sides = [row["features"].get(feature, 0.0) > threshold for row in labelled]
            if min(sides.count(True), sides.count(False)) >= 2:
                candidates.append((feature, threshold, sides))
    if not candidates:
        raise StumpCandidateUnavailable("training split has no usable stump splits")
    frequencies = Counter(row["label"] for row in labelled)
    sample_weights = [len(labelled) / (len(frequencies) * frequencies[row["label"]]) for row in labelled]
    scores = [{option: 0.0 for option in options} for _ in labelled]
    splits, weights = [], {}
    for step in range(MAX_STUMPS):
        residuals = []
        for row, score in zip(labelled, scores, strict=True):
            legal = _legal_options(row, options)
            probabilities = _softmax({option: score[option] for option in legal})
            residuals.append({option: float(row["label"] == option) - probabilities[option] for option in legal})
        best = None
        for feature, threshold, sides in candidates:
            sums = [{option: 0.0 for option in options} for _ in range(2)]
            counts = [{option: 0.0 for option in options} for _ in range(2)]
            for side, residual, weight in zip(sides, residuals, sample_weights, strict=True):
                for option, value in residual.items():
                    sums[side][option] += weight * value
                    counts[side][option] += weight
            gain = sum(sums[side][option] ** 2 / (counts[side][option] + 1)
                       for side in range(2) for option in options)
            if best is None or gain > best[0]:
                best = (gain, feature, threshold, sides, sums, counts)
        gain, feature, threshold, sides, sums, counts = best
        if gain <= 1e-12:
            break
        leaves = [{option: 0.3 * sums[side][option] / (counts[side][option] + 1)
                   for option in options} for side in range(2)]
        splits.append([feature, threshold])
        for side in range(2):
            weights[f"split{step}={str(bool(side)).lower()}"] = leaves[side]
        for side, score in zip(sides, scores, strict=True):
            for option in options:
                score[option] += leaves[side][option]
    if not splits:
        raise StumpCandidateUnavailable("training produced no stump updates")
    return splits, {option: 0.0 for option in options}, weights


def train(manifest, role, seed=17, *, evaluate_test=True, teacher_quality=None):
    if type(seed) is not int or seed < 0:
        raise ValueError("seed must be non-negative")
    from .decision_training_admission import decision_training_admission
    data_class = decision_training_admission(manifest, role, teacher_quality)
    from tools.model_training.teacher_evidence_identity import teacher_evidence_identity
    teacher_evidence = teacher_evidence_identity(teacher_quality, data_class)
    rows, options, digest = _validated_rows(manifest, role)
    splits, bias, weights = _fit_stumps([row for row in rows if row["split"] == "train"], options)
    transformed = {name: [{**row, "features": stump_features(row["features"], splits)}
                          for row in rows if row["split"] == name] for name in ("train", "dev", "test")}
    temperature, minimum, dev = _dev_thresholds(transformed["dev"], bias, weights, options)
    linear = {"format": _FORMAT, "role": role, "options": options, "bias": bias, "weights": weights,
              "temperature": temperature, "min_probability": minimum, "min_margin": dev["min_margin"]}
    artifact = {"format": FORMAT, "linear": linear, "splits": splits}
    report = {"schema_version": 1, "data_class": data_class, "teacher_evidence_identity": teacher_evidence, "role": role, "dataset_manifest_sha256": digest,
              "recipe": {"algorithm": "multinomial-gradient-boosted-stumps", "max_stumps": MAX_STUMPS,
                         "learning_rate": 0.3, "feature_limit": 64, "threshold_limit": 8,
                         "class_weighting": "inverse_frequency"},
              "seed": seed, "split_counts": {key: len(value) for key, value in transformed.items()},
              "group_counts": {key: len({row["group_id"] for row in value}) for key, value in transformed.items()},
              "dev_tuning": {"temperature": temperature, **dev},
              "test": _metrics(transformed["test"], bias, weights, options, temperature, minimum, dev["min_margin"])
                      if evaluate_test else None,
              "test_calibration": _calibration_metrics(transformed["test"], bias, weights, options, temperature)
                                  if evaluate_test else None,
              "artifact_sha256": _sha256(_canonical(artifact)),
              "qualification": "training_only_not_qualified", "activation": "not_performed"}
    return artifact, report
