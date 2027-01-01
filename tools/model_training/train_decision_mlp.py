"""Train a bounded, portable CPU MLP on approved typed Decision features."""
from collections import Counter
import math
import random

from local_ai_hub.mlp_decisions import FORMAT, MAX_HIDDEN, MAX_INPUTS, MAX_OPTIONS, mlp_logits
from .train_decision_classical import (
    _FORMAT, _calibration_metrics, _canonical, _dev_thresholds, _legal_options,
    _metrics, _sha256, _softmax, _validated_rows,
)


class MlpCandidateUnavailable(ValueError):
    """The training data exceeds the supported compact network contract."""


def _fit(rows, options, seed):
    labelled = [row for row in rows if row["label"] is not None]
    frequency = Counter(name for row in labelled for name in row["features"])
    features = sorted(frequency, key=lambda name: (-frequency[name], name))[:MAX_INPUTS]
    if not features or len(options) > MAX_OPTIONS:
        raise MlpCandidateUnavailable("compact MLP needs features and at most 32 options")
    values = [[max(-1e6, min(1e6, row["features"].get(name, 0.0))) for name in features] for row in labelled]
    means = [sum(row[i] for row in values) / len(values) for i in range(len(features))]
    scales = [max(1.0, math.sqrt(sum((row[i] - means[i]) ** 2 for row in values) / len(values)))
              for i in range(len(features))]
    inputs = [[max(-5.0, min(5.0, (x - mean) / scale))
               for x, mean, scale in zip(row, means, scales, strict=True)] for row in values]
    rng = random.Random(seed)
    hidden = MAX_HIDDEN
    network = {"features": features, "means": means, "scales": scales,
               "hidden_weights": [[rng.uniform(-0.2, 0.2) for _ in features] for _ in range(hidden)],
               "hidden_bias": [0.0] * hidden,
               "output_weights": [[rng.uniform(-0.2, 0.2) for _ in range(hidden)] for _ in options],
               "output_bias": [0.0] * len(options)}
    frequency = Counter(row["label"] for row in labelled)
    order = list(range(len(labelled)))
    rate, decay = 0.03, 0.0001
    for _ in range(60):
        rng.shuffle(order)
        for index in order:
            row, x = labelled[index], inputs[index]
            h = [math.tanh(b + sum(w * v for w, v in zip(weights, x, strict=True)))
                 for weights, b in zip(network["hidden_weights"], network["hidden_bias"], strict=True)]
            logits = {option: network["output_bias"][j] + sum(w * v for w, v in zip(
                network["output_weights"][j], h, strict=True)) for j, option in enumerate(options)}
            legal = _legal_options(row, options)
            probabilities = _softmax({option: logits[option] for option in legal})
            importance = len(labelled) / (len(frequency) * frequency[row["label"]])
            delta = [importance * (probabilities.get(option, 0.0) - (option == row["label"]))
                     if option in legal else 0.0 for option in options]
            hidden_delta = [(1 - h[k] ** 2) * sum(delta[j] * network["output_weights"][j][k]
                            for j in range(len(options))) for k in range(hidden)]
            for j in range(len(options)):
                network["output_bias"][j] -= rate * delta[j]
                for k in range(hidden):
                    w = network["output_weights"][j][k]
                    network["output_weights"][j][k] -= rate * (delta[j] * h[k] + decay * w)
            for k in range(hidden):
                network["hidden_bias"][k] -= rate * hidden_delta[k]
                for i, value in enumerate(x):
                    w = network["hidden_weights"][k][i]
                    network["hidden_weights"][k][i] -= rate * (hidden_delta[k] * value + decay * w)
    return network


def train(manifest, role, seed=17, *, evaluate_test=True, teacher_quality=None):
    if type(seed) is not int or seed < 0:
        raise ValueError("seed must be non-negative")
    from .decision_training_admission import decision_training_admission
    data_class = decision_training_admission(manifest, role, teacher_quality)
    from tools.model_training.teacher_evidence_identity import teacher_evidence_identity
    teacher_evidence = teacher_evidence_identity(teacher_quality, data_class)
    rows, options, digest = _validated_rows(manifest, role)
    network = _fit([row for row in rows if row["split"] == "train"], options, seed)
    transformed = {name: [{**row, "features": {f"logit{i}": value for i, value in enumerate(
        mlp_logits(row["features"], network))}} for row in rows if row["split"] == name]
        for name in ("train", "dev", "test")}
    bias = dict.fromkeys(options, 0.0)
    weights = {f"logit{i}": {option: 1.0} for i, option in enumerate(options)}
    temperature, minimum, dev = _dev_thresholds(transformed["dev"], bias, weights, options)
    linear = {"format": _FORMAT, "role": role, "options": options, "bias": bias, "weights": weights,
              "temperature": temperature, "min_probability": minimum, "min_margin": dev["min_margin"]}
    artifact = {"format": FORMAT, "linear": linear, "network": network}
    report = {"schema_version": 1, "data_class": data_class, "teacher_evidence_identity": teacher_evidence, "role": role, "dataset_manifest_sha256": digest,
              "recipe": {"algorithm": "one-hidden-layer-tanh-sgd", "hidden": MAX_HIDDEN,
                         "input_limit": MAX_INPUTS, "epochs": 60, "learning_rate": 0.03,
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
