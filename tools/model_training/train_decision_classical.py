"""Train a small CPU decision classifier from a hashed approved manifest.

This command creates an artifact only. It does not activate or qualify it.
Dataset labels must come from the human-approved events in ModelPipelineStore.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import random
import sys
import tempfile
from typing import Any, Mapping

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

try:
    from local_ai_hub.classical_decisions import _encode_features
except ImportError:  # Running the script directly from a source checkout.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from local_ai_hub.classical_decisions import _encode_features


from local_ai_hub.training_teacher import validate_teacher_proposal
from local_ai_hub.pipeline_manifest_validation import validate_capture_time_split

_FORMAT = "local-ai-hub-linear-decision-v1"
MODEL_STORE_ROOT = Path("C:/AI/models")
_MAX_RUNTIME_ARTIFACT_BYTES = 4 * 1024 * 1024
_MAX_REPORT_BYTES = 8 * 1024 * 1024
_SPLITS = {"train", "dev", "test"}


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _under_root(target: str | Path, root: str | Path, label: str) -> tuple[Path, Path]:
    root_path = Path(root).expanduser().resolve(strict=True)
    target_path = Path(target).expanduser().resolve(strict=False)
    try:
        target_path.relative_to(root_path)
    except ValueError as exc:
        raise ValueError(f"{label} must remain under its approved root") from exc
    return target_path, root_path


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _near_feature_value(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, str):
        return " ".join(value.casefold().split())
    if isinstance(value, (int, float)):
        number = float(value)
        return 0.0 if number == 0 else format(number, ".3g")
    raise ValueError("decision features must be scalar")


def _softmax(scores: Mapping[str, float], temperature: float = 1.0) -> dict[str, float]:
    scaled = {key: value / temperature for key, value in scores.items()}
    peak = max(scaled.values())
    exp = {key: math.exp(max(-80.0, value - peak)) for key, value in scaled.items()}
    total = sum(exp.values())
    return {key: value / total for key, value in exp.items()}


def _approved_decision_label(approval: Mapping[str, Any], row: Mapping[str, Any],
                             sample: Mapping[str, Any], features: Mapping[str, Any],
                             options: list[str], role: str) -> str | None:
    """Bind structured adjudications to this exact captured example."""
    proposal = approval.get("approved_proposal")
    if proposal is None:
        if approval.get("human_approved") is not True:
            raise ValueError("direct approved decision lacks explicit human approval")
        if approval["label"] not in options:
            raise ValueError("approved label is outside allowed_options")
        return approval["label"]
    if not isinstance(proposal, Mapping) or not validate_teacher_proposal(proposal).verified:
        raise ValueError("invalid approved decision proposal")
    from local_ai_hub.training_teacher_worker import TeacherQueueWorker

    expected_input = TeacherQueueWorker._captured_input("decision", sample)
    if (proposal["task"] != "decision" or proposal["example_id"] != row["record_id"]
            or proposal["input"] != expected_input):
        raise ValueError("approved decision proposal does not match captured input")
    if (approval.get("human_approved") is not True
            or approval["label"] != _canonical(proposal["label"]).decode("utf-8")):
        raise ValueError("approved decision label does not match proposal")
    receipt = approval.get("review_receipt")
    decision = approval.get("decision")
    if (not isinstance(receipt, Mapping) or receipt.get("version") != "teacher-independent-review-v1"
            or receipt.get("human_approved") is not False
            or receipt.get("status") not in ("agreement", "disagreement")
            or decision not in ("primary", "secondary")):
        raise ValueError("approved decision lacks independent review evidence")
    hashes = receipt.get("proposal_sha256")
    if (not isinstance(hashes, list) or len(hashes) != 2
            or hashes[0 if decision == "primary" else 1] != _sha256(_canonical(proposal))):
        raise ValueError("approved decision proposal differs from review receipt")
    return proposal["label"]["selected"]


def _validated_rows(manifest: Mapping[str, Any], role: str) -> tuple[list[dict[str, Any]], list[str], str]:
    fields = {"schema_version", "task_type", "examples", "sha256"}
    if (set(manifest) not in (fields, fields | {"split_policy"})
            or type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1):
        raise ValueError("unsupported approved decision manifest schema")
    validate_capture_time_split(manifest)
    digest = manifest.get("sha256")
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    if not isinstance(digest, str) or _sha256(_canonical(body)) != digest:
        raise ValueError("decision manifest sha256 does not match contents")
    task_type = manifest.get("task_type")
    if not isinstance(task_type, str) or not task_type:
        raise ValueError("manifest task_type is missing")
    source_rows = manifest.get("examples")
    if not isinstance(source_rows, list) or not source_rows:
        raise ValueError("manifest has no approved examples")

    groups: dict[str, str] = {}
    feature_examples: dict[str, tuple[str, str]] = {}
    near_feature_splits: dict[str, str] = {}
    rows: list[dict[str, Any]] = []
    options_by_split: dict[str, set[str]] = {split: set() for split in _SPLITS}
    split_labels: dict[str, set[str]] = {split: set() for split in _SPLITS}
    for row in source_rows:
        fields = {"record_id", "group_id", "split", "task_types", "sample", "events"}
        if "split_policy" in manifest:
            fields.add("capture_time")
        if not isinstance(row, dict) or set(row) != fields:
            raise ValueError("manifest row fields do not match schema")
        split, group = row["split"], row["group_id"]
        if split not in _SPLITS or not isinstance(group, str) or not group:
            raise ValueError("manifest row has invalid split or group")
        previous = groups.setdefault(group, split)
        if previous != split:
            raise ValueError("independent group crosses dataset splits")
        if not isinstance(row["task_types"], list) or task_type not in row["task_types"]:
            raise ValueError("manifest row does not belong to requested task type")
        sample = row["sample"]
        if not isinstance(sample, dict) or sample.get("role", task_type) != role:
            raise ValueError("example role does not match requested role")
        if not isinstance(sample.get("contract_version"), str) or not sample["contract_version"].strip():
            raise ValueError("example contract_version is missing")
        if not isinstance(sample.get("provenance"), Mapping) or not sample["provenance"]:
            raise ValueError("example provenance is missing")
        features_obj = sample.get("input")
        if not isinstance(features_obj, Mapping):
            raise ValueError("example input must be a typed feature object")
        features = features_obj.get("features")
        if not isinstance(features, Mapping):
            raise ValueError("example input.features must be an object")
        encoded = _encode_features(features)
        if not encoded:
            raise ValueError("empty feature vectors are not trainable")
        options = sample.get("allowed_options")
        if (not isinstance(options, list) or len(options) < 2
                or any(not isinstance(item, str) or not item for item in options)
                or "ABSTAIN" in options or len(set(options)) != len(options)):
            raise ValueError("example needs unique allowed_options")
        options_by_split[split].update(options)
        events = row["events"]
        approvals = [event for event in events if isinstance(event, dict) and event.get("stage") == "approved"]
        if not approvals or not isinstance(events, list) or events[-1] not in approvals:
            raise ValueError("example lacks a final approved label event")
        approval = approvals[-1]
        if any(not isinstance(approval.get(key), str) or not approval[key].strip()
               for key in ("reviewer", "reason", "label")):
            raise ValueError("approved label needs human reviewer, reason, and label")
        label = _approved_decision_label(approval, row, sample, features, options, role)
        feature_digest = _sha256(_canonical({
            "role": role,
            "contract_version": sample["contract_version"],
            "allowed_options": sorted(options),
            "features": features,
        }))
        previous_feature = feature_examples.get(feature_digest)
        if previous_feature is not None:
            previous_split, previous_label = previous_feature
            if previous_split != split:
                raise ValueError("identical decision features cross dataset splits")
            if previous_label != label:
                raise ValueError("identical decision features have conflicting approved labels")
            raise ValueError("duplicate decision feature example in dataset")
        feature_examples[feature_digest] = (split, label)
        # A changed legal mask or contract version must not hide a related
        # input from the split leakage check.
        near_digest = _sha256(_canonical({
            "role": role,
            "features": {name: _near_feature_value(value) for name, value in features.items()},
        }))
        previous_near_split = near_feature_splits.get(near_digest)
        if previous_near_split is not None and previous_near_split != split:
            raise ValueError("near-duplicate decision features cross dataset splits")
        near_feature_splits[near_digest] = split
        if label is not None:
            split_labels[split].add(label)
        rows.append({"split": split, "group_id": group, "near_feature_sha256": near_digest,
                     "features": encoded, "label": label,
                     "legal_options": list(options)})
    if any(not any(row["split"] == split for row in rows) for split in _SPLITS):
        raise ValueError("train, dev, and test splits must all be non-empty")
    if len(split_labels["train"]) < 2:
        raise ValueError("train split needs at least two observed labels")
    if len(groups) < 3:
        raise ValueError("at least three independent groups are required")
    if (options_by_split["dev"] | options_by_split["test"]) - options_by_split["train"]:
        raise ValueError("held-out decision options were not present in training")
    return rows, sorted(options_by_split["train"]), digest


def _fit(rows: list[dict[str, Any]], options: list[str], *, seed: int,
         epochs: int = 400, learning_rate: float = 0.15, l2: float = 1e-4,
         class_weighting: str = "inverse_frequency") -> tuple[dict[str, float], dict[str, dict[str, float]]]:
    features = sorted({feature for row in rows for feature in row["features"]})
    scales = {
        feature: max(1.0, max(abs(row["features"].get(feature, 0.0)) for row in rows))
        for feature in features
    }
    bias = {option: 0.0 for option in options}
    weights = {feature: {option: 0.0 for option in options} for feature in features}
    counts = {option: sum(row["label"] == option for row in rows) for option in options}
    n = len(rows)
    if class_weighting not in ("inverse_frequency", "uniform"):
        raise ValueError("unsupported class weighting")
    class_weight = {option: (n / (len(options) * max(1, count)) if class_weighting == "inverse_frequency" else 1.0)
                    for option, count in counts.items()}
    rng = random.Random(seed)
    order = list(range(n))
    for _epoch in range(epochs):
        rng.shuffle(order)
        grad_bias = {option: 0.0 for option in options}
        grad_weights = {feature: {option: 0.0 for option in options} for feature in features}
        normalizer = 0.0
        for index in order:
            row = rows[index]
            scale = class_weight[row["label"]]
            normalizer += scale
            legal = _legal_options(row, options)
            if row["label"] not in legal:
                raise ValueError("training label is outside legal options")
            scores = {option: bias[option] for option in legal}
            for feature, value in row["features"].items():
                feature_row = weights[feature]
                for option in legal:
                    scores[option] += feature_row[option] * (value / scales[feature])
            probs = _softmax(scores)
            for option in legal:
                error = (probs[option] - (1.0 if option == row["label"] else 0.0)) * scale
                grad_bias[option] += error
                for feature, value in row["features"].items():
                    grad_weights[feature][option] += error * (value / scales[feature])
        divisor = max(1.0, normalizer)
        for option in options:
            bias[option] -= learning_rate * grad_bias[option] / divisor
        for feature in features:
            for option in options:
                gradient = grad_weights[feature][option] / divisor + l2 * weights[feature][option]
                weights[feature][option] -= learning_rate * gradient
    sparse = {feature: {option: value / scales[feature] for option, value in row.items()
                        if abs(value / scales[feature]) > 1e-12}
              for feature, row in weights.items()}
    return bias, {feature: row for feature, row in sparse.items() if row}


def _legal_options(row: Mapping[str, Any], options: list[str]) -> list[str]:
    legal = row.get("legal_options", options)
    if (type(legal) is not list or len(legal) < 2 or any(type(item) is not str for item in legal)
            or len(set(legal)) != len(legal) or not set(legal) <= set(options)):
        raise ValueError("invalid row legal options")
    return legal


def _predict(features: Mapping[str, float], bias: Mapping[str, float],
             weights: Mapping[str, Mapping[str, float]], options: list[str], temperature: float) -> dict[str, float]:
    scores = {option: bias[option] for option in options}
    for feature, value in features.items():
        row = weights.get(feature)
        if row:
            for option in options:
                scores[option] += row.get(option, 0.0) * value
    return _softmax(scores, temperature)


def _threshold_grid(values: list[float], limit: int = 24) -> list[float]:
    """Bound threshold search using deterministic quantiles of dev scores."""
    if limit < 3:
        raise ValueError("threshold grid needs at least three points")
    observed = sorted({round(value, 4) for value in values} - {0.0, 1.0})
    slots = limit - 2
    if len(observed) > slots:
        observed = [observed[index * (len(observed) - 1) // (slots - 1)] for index in range(slots)] if slots > 1 else [observed[len(observed) // 2]]
    return sorted({0.0, 1.0, *observed})


def _dev_thresholds(rows: list[dict[str, Any]], bias: Mapping[str, float],
                    weights: Mapping[str, Mapping[str, float]], options: list[str]) -> tuple[float, float, dict[str, float]]:
    temperatures = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0)
    best_temperature = 1.0
    best_loss = float("inf")
    for temperature in temperatures:
        loss = 0.0
        for row in rows:
            probabilities = _predict(row["features"], bias, weights, _legal_options(row, options), temperature)
            if row["label"] is not None:
                loss -= math.log(max(1e-12, probabilities[row["label"]]))
        loss /= max(1, sum(row["label"] is not None for row in rows))
        if loss < best_loss:
            best_loss, best_temperature = loss, temperature
    probabilities = [_predict(row["features"], bias, weights, _legal_options(row, options), best_temperature) for row in rows]
    probability_floors = _threshold_grid([value for item in probabilities for value in item.values()])
    # Scores and winning labels are immutable across the threshold sweep.
    ranked_rows = []
    for row, probs in zip(rows, probabilities):
        ranked = sorted(probs.values(), reverse=True)
        ranked_rows.append((
            ranked[0], ranked[0] - ranked[1],
            max(probs, key=lambda option: (probs[option], option)) == row["label"],
            row["label"] is None,
        ))
    margin_floors = _threshold_grid([margin for _, margin, _, _ in ranked_rows])
    abstention_count = sum(row["label"] is None for row in rows)
    best = (-1.0, -1.0, 0.0, 0.0)
    for minimum in probability_floors:
        for margin_floor in margin_floors:
            accepted = correct = accepted_abstentions = 0
            for top, margin, hit, abstention in ranked_rows:
                if top >= minimum and margin >= margin_floor:
                    accepted += 1
                    correct += hit
                    accepted_abstentions += abstention
            coverage = accepted / len(rows)
            if abstention_count:
                rejected_abstentions = abstention_count - accepted_abstentions
                score = (correct + rejected_abstentions) / len(rows)
            else:
                if coverage < 0.5 or not accepted:
                    continue
                accuracy = correct / accepted
                score = 0.75 * accuracy + 0.25 * coverage
            candidate = (score, coverage, minimum, margin_floor)
            if candidate > best:
                best = candidate
    accepted = correct = 0
    for top, margin, hit, _ in ranked_rows:
        if top >= best[2] and margin >= best[3]:
            accepted += 1
            correct += hit
    return best_temperature, best[2], {"min_margin": best[3], "dev_coverage": best[1],
                                       "dev_selective_accuracy": correct / accepted if accepted else 0.0}


def _metrics(rows: list[dict[str, Any]], bias: Mapping[str, float], weights: Mapping[str, Mapping[str, float]],
             options: list[str], temperature: float, minimum: float, margin_floor: float,
             *, abstain_empty: bool = False) -> dict[str, Any]:
    confusion = {actual: {predicted: 0 for predicted in [*options, "ABSTAIN"]} for actual in [*options, "ABSTAIN"]}
    accepted = correct = false_acceptance = 0
    for row in rows:
        probs = _predict(row["features"], bias, weights, _legal_options(row, options), temperature)
        ranked = sorted(((value, option) for option, value in probs.items()), reverse=True)
        prediction = ranked[0][1] if (not (abstain_empty and not row["features"])
            and ranked[0][0] >= minimum and ranked[0][0] - ranked[1][0] >= margin_floor) else "ABSTAIN"
        actual = row["label"] if row["label"] is not None else "ABSTAIN"
        confusion[actual][prediction] += 1
        if prediction != "ABSTAIN":
            accepted += 1
            correct += prediction == actual
            false_acceptance += actual == "ABSTAIN"
    f1s = []
    for option in options:
        tp = confusion[option][option]
        fp = sum(confusion[actual][option] for actual in confusion if actual != option)
        fn = sum(confusion[option][predicted] for predicted in confusion[option] if predicted != option)
        f1s.append(2 * tp / max(1, 2 * tp + fp + fn))
    abstention_examples = sum(row["label"] is None for row in rows)
    return {
        "count": len(rows), "coverage": accepted / len(rows),
        "abstention_examples": abstention_examples,
        "false_acceptance": false_acceptance,
        "false_acceptance_rate": false_acceptance / abstention_examples if abstention_examples else None,
        "false_accepts": accepted - correct,
        "false_accept_rate": (accepted - correct) / len(rows),
        "selective_error_rate": (accepted - correct) / accepted if accepted else None,
        "accuracy_all": correct / len(rows),
        "selective_accuracy": correct / accepted if accepted else 0.0,
        "macro_f1": sum(f1s) / len(f1s), "confusion": confusion,
    }


def _calibration_metrics(rows: list[dict[str, Any]], bias: Mapping[str, float],
                         weights: Mapping[str, Mapping[str, float]], options: list[str],
                         temperature: float, *, abstain_empty: bool = False) -> dict[str, Any]:
    """Report top-label reliability before confidence abstention on the untouched test split."""
    bins = [{"count": 0, "confidence_sum": 0.0, "correct": 0} for _ in range(10)]
    brier_sum = 0.0
    labelled = 0
    for row in rows:
        if abstain_empty and not row["features"]:
            continue
        probabilities = _predict(row["features"], bias, weights, _legal_options(row, options), temperature)
        predicted = max(probabilities, key=lambda option: (probabilities[option], option))
        confidence = probabilities[predicted]
        bucket = bins[min(9, int(confidence * 10))]
        bucket["count"] += 1
        bucket["confidence_sum"] += confidence
        bucket["correct"] += predicted == row["label"]
        if row["label"] is not None:
            labelled += 1
            brier_sum += sum((probabilities.get(option, 0.0) - (option == row["label"])) ** 2 for option in options)
    reliability = [
        {"count": bucket["count"],
         "mean_confidence": bucket["confidence_sum"] / bucket["count"] if bucket["count"] else None,
         "accuracy": bucket["correct"] / bucket["count"] if bucket["count"] else None}
        for bucket in bins
    ]
    scored = sum(bucket["count"] for bucket in reliability)
    error = sum(bucket["count"] * abs(bucket["mean_confidence"] - bucket["accuracy"])
                for bucket in reliability if bucket["count"]) / scored if scored else None
    return {"count": len(rows), "scored_count": scored, "unscored_count": len(rows) - scored,
            "bins": reliability, "top_label_ece": error,
            "brier_labelled_count": labelled,
            "multiclass_brier": brier_sum / labelled if labelled else None,
            "abstention_policy": "abstention_is_incorrect_for_top_label"}


def _linked_training_groups(rows):
    """Join provenance groups connected by near-identical captured features."""
    parent = {}

    def find(group):
        parent.setdefault(group, group)
        while parent[group] != group:
            parent[group] = parent[parent[group]]
            group = parent[group]
        return group

    seen = {}
    for row in rows:
        group = row["group_id"]
        find(group)
        identity = row.get("near_feature_sha256")
        if identity is not None:
            if identity in seen:
                left, right = find(group), find(seen[identity])
                if left != right:
                    parent[max(left, right)] = min(left, right)
            else:
                seen[identity] = group
    return {group: find(group) for group in parent}


def _grouped_regularization(rows: list[dict[str, Any]], options: list[str], seed: int, *, fold_transform=None) -> tuple[float, dict[str, Any]]:
    """Select regularization on training groups only. Never inspect dev or test."""
    if any(row["split"] != "train" for row in rows):
        raise ValueError("grouped selection accepts training rows only")
    labelled = [row for row in rows if row["label"] is not None]
    linked = _linked_training_groups(rows)
    groups = sorted({linked[row["group_id"]] for row in labelled},
                    key=lambda group: (_sha256(_canonical([seed, group])), group))
    default = 1e-4
    if len(groups) < 3:
        return default, {"status": "unavailable", "reason": "fewer_than_three_labelled_groups"}
    folds = {group: index % 3 for index, group in enumerate(groups)}
    partitions = []
    for fold in range(3):
        fit = [row for row in labelled if folds[linked[row["group_id"]]] != fold]
        held = [row for row in labelled if folds[linked[row["group_id"]]] == fold]
        if not held or len({row["label"] for row in fit}) < 2:
            return default, {"status": "unavailable", "reason": "fold_missing_training_classes"}
        if fold_transform is not None:
            fit, held = fold_transform(fit, held)
        partitions.append((fit, held))
    candidates = []
    for weighting in ("inverse_frequency", "uniform"):
        for l2 in (default, 1e-2):
            for rate in (0.15, 0.45):
                loss = count = 0
                for fold, (fit, held) in enumerate(partitions):
                    bias, weights = _fit(fit, options, seed=seed + fold, epochs=80, l2=l2,
                                         learning_rate=rate, class_weighting=weighting)
                    for row in held:
                        probs = _predict(row["features"], bias, weights, _legal_options(row, options), 1.0)
                        loss -= math.log(max(1e-12, probs[row["label"]]))
                        count += 1
                candidates.append({"l2": l2, "class_weighting": weighting, "learning_rate": rate,
                                   "mean_log_loss": loss / count})
    selected = min(candidates, key=lambda candidate: (candidate["mean_log_loss"], candidate["l2"],
                                                       candidate["class_weighting"], candidate["learning_rate"]))
    return selected["l2"], {"status": "selected", "folds": 3, "groups": len(groups),
                            "epochs_per_fold": 80, "candidates": candidates, "selected_l2": selected["l2"],
                            "selected_class_weighting": selected["class_weighting"],
                            "selected_learning_rate": selected["learning_rate"]}


def train_manifest(manifest: Mapping[str, Any], *, role: str, seed: int = 17, evaluate_test: bool = True, teacher_quality=None) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(role, str) or not role.strip():
        raise ValueError("role must be non-empty")
    if type(seed) is not int or seed < 0:
        raise ValueError("seed must be a non-negative integer")
    from tools.model_training.decision_training_admission import decision_training_admission
    data_class = decision_training_admission(manifest, role, teacher_quality)
    from tools.model_training.teacher_evidence_identity import teacher_evidence_identity
    teacher_evidence = teacher_evidence_identity(teacher_quality, data_class)
    rows, options, dataset_sha = _validated_rows(manifest, role)
    splits = {name: [row for row in rows if row["split"] == name] for name in _SPLITS}
    l2, grouped_validation = _grouped_regularization(splits["train"], options, seed)
    weighting = grouped_validation.get("selected_class_weighting", "inverse_frequency")
    rate = grouped_validation.get("selected_learning_rate", 0.15)
    bias, weights = _fit([row for row in splits["train"] if row["label"] is not None], options,
                         seed=seed, l2=l2, learning_rate=rate, class_weighting=weighting)
    temperature, min_probability, dev = _dev_thresholds(splits["dev"], bias, weights, options)
    # Test data is touched only here, after every train/dev parameter is fixed.
    test = _metrics(splits["test"], bias, weights, options, temperature, min_probability, dev["min_margin"]) if evaluate_test else None
    artifact = {
        "format": _FORMAT, "role": role, "options": options,
        "bias": bias, "weights": weights, "temperature": temperature,
        "min_probability": min_probability, "min_margin": dev["min_margin"],
    }
    report = {
        "schema_version": 1, "data_class": data_class, "teacher_evidence_identity": teacher_evidence, "role": role, "dataset_manifest_sha256": dataset_sha,
        "recipe": {"algorithm": "sparse-multinomial-logistic-sgd", "epochs": 400,
                   "learning_rate": rate, "l2": l2, "class_weighting": weighting},
        "grouped_validation": grouped_validation,
        "seed": seed, "split_counts": {key: len(value) for key, value in splits.items()},
        "group_counts": {key: len({row["group_id"] for row in value}) for key, value in splits.items()},
        "dev_tuning": {"temperature": temperature, **dev}, "test": test,
        "test_calibration": _calibration_metrics(splits["test"], bias, weights, options, temperature) if evaluate_test else None,
        "artifact_sha256": _sha256(_canonical(artifact)),
        "qualification": "training_only_not_qualified",
        "activation": "not_performed",
    }
    return artifact, report


def _write_once(path: str | Path, value: Mapping[str, Any], *, max_bytes: int | None = None, newline: bool = True) -> str:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    raw = _canonical(dict(value)) + (b"\n" if newline else b"")
    if max_bytes is not None and len(raw) > max_bytes:
        raise ValueError(f"serialized output exceeds {max_bytes}-byte limit")
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, target)
        os.unlink(temporary)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return _sha256(raw)


def write_artifact(path: str | Path, artifact: Mapping[str, Any]) -> str:
    """Atomically create runtime JSON artifact once; return persisted-byte SHA-256."""
    return _write_once(path, artifact, max_bytes=_MAX_RUNTIME_ARTIFACT_BYTES, newline=False)


def write_report(path: str | Path, report: Mapping[str, Any]) -> str:
    """Persist training metrics without creating a qualification receipt."""
    if (report.get("qualification") != "training_only_not_qualified"
            or report.get("activation") != "not_performed"):
        raise ValueError("training report must remain unqualified and inactive")
    return _write_once(path, report, max_bytes=_MAX_REPORT_BYTES)


def orchestrator_adapter(
    manifest: Mapping[str, Any], *, role: str, artifact_path: str | Path,
    report_path: str | Path, seed: int = 17, output_root: str | Path | None = None,
    trainer_id: str = "decision_classical", teacher_quality=None,
    model_store_root: str | Path = MODEL_STORE_ROOT,
):
    """Bind an approved manifest to the shared durable CPU training runner.

    The manifest stays in the worker closure, not in the persisted job recipe.
    Existing identical outputs are reused after a partial write; changed outputs
    fail closed. The adapter returns metrics and file digests, never row content.
    """
    if not isinstance(manifest, Mapping):
        raise ValueError("approved decision manifest must be an object")
    manifest_snapshot = json.loads(_canonical(dict(manifest)).decode("utf-8"))
    quality_snapshot = json.loads(_canonical(teacher_quality))
    artifact_target, model_store_path = _under_root(artifact_path, model_store_root, "Decision model output")
    report_target = Path(report_path).expanduser().resolve(strict=False)
    output_root_path = None
    if output_root is not None:
        report_target, output_root_path = _under_root(report_target, output_root, "training report output")
    if artifact_target == report_target:
        raise ValueError("artifact and report output paths must differ")
    expected_manifest_sha = manifest_snapshot.get("sha256")
    if not isinstance(expected_manifest_sha, str):
        raise ValueError("approved decision manifest needs its canonical sha256")

    def persist(path: Path, value: Mapping[str, Any], writer, max_bytes: int) -> str:
        expected = _canonical(dict(value)) + (b"" if writer is write_artifact else b"\n")
        if len(expected) > max_bytes:
            raise ValueError(f"serialized output exceeds {max_bytes}-byte limit")
        if path.is_symlink():
            raise ValueError("training output cannot be a symlink")
        if path.exists():
            raw = path.read_bytes()
            if raw != expected:
                raise FileExistsError(f"training output differs from deterministic retry: {path.name}")
            return _sha256(raw)
        return writer(path, value)

    def run(job: Mapping[str, Any]) -> dict[str, Any]:
        if job.get("manifest_sha256") != expected_manifest_sha:
            raise ValueError("orchestrator job manifest digest does not match bound approved data")
        recipe = job.get("recipe")
        expected_recipe = {
            "trainer": trainer_id, "kind": "decision_classical",
            "role": role, "seed": seed, "trainer_version": 1,
        }
        if not isinstance(recipe, Mapping) or dict(recipe) != expected_recipe:
            raise ValueError("orchestrator recipe does not match bound Decision trainer")
        artifact, report = train_manifest(manifest_snapshot, role=role, seed=seed, teacher_quality=quality_snapshot)
        artifact_file_sha = persist(artifact_target, artifact, write_artifact, _MAX_RUNTIME_ARTIFACT_BYTES)
        report["artifact_sha256"] = artifact_file_sha
        report_file_sha = persist(report_target, report, write_report, _MAX_REPORT_BYTES)
        artifact_display = str(artifact_target.relative_to(model_store_path))
        report_display = str(report_target.relative_to(output_root_path)) if output_root_path else report_target.name
        return {
            "artifact": artifact_display,
            "report": report_display,
            "example_count": sum(report["split_counts"].values()),
            "dataset_manifest_sha256": expected_manifest_sha,
            "artifact_sha256": artifact_file_sha,
            "artifact_file_sha256": artifact_file_sha,
            "report_sha256": report_file_sha,
            "report_file_sha256": report_file_sha,
            "test": report["test"],
            "qualification": report["qualification"],
            "activation": report["activation"],
        }

    return run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--role", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report-output", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--teacher-quality", type=Path, help="Pinned teacher quality evidence JSON for reviewed data")
    args = parser.parse_args(argv)
    artifact_output, _model_store = _under_root(args.output, MODEL_STORE_ROOT, "Decision model output")
    report_output = args.report_output.expanduser().resolve(strict=False)
    if artifact_output == report_output:
        raise ValueError("artifact and report output paths must differ")
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    quality = json.loads(args.teacher_quality.read_text(encoding="utf-8")) if args.teacher_quality else None
    artifact, report = train_manifest(manifest, role=args.role, seed=args.seed, teacher_quality=quality)
    artifact_sha = write_artifact(artifact_output, artifact)
    report["artifact_sha256"] = artifact_sha
    write_report(report_output, report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
