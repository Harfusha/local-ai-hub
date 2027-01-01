"""Grouped training-only cross-validation for typed Decision logistic models."""
import argparse
import hashlib
import json
from pathlib import Path

from .qualification import _metrics
from .train_decision_classical import (
    _canonical, _fit, _legal_options, _near_feature_value, _predict, _validated_rows,
)
from .training_preflight import _pinned_manifest


def _folds(source, rows, folds, seed):
    """Keep groups and near-identical feature vectors together within train."""
    parent = {}

    def find(group):
        parent.setdefault(group, group)
        while parent[group] != group:
            parent[group] = parent[parent[group]]
            group = parent[group]
        return group

    def union(a, b):
        a, b = find(a), find(b)
        if a != b:
            parent[max(a, b)] = min(a, b)

    seen = {}
    for raw, row in zip(source, rows, strict=True):
        if row["split"] != "train":
            continue
        group = row["group_id"]
        find(group)
        features = raw["sample"]["input"]["features"]
        identity = _canonical({key: _near_feature_value(value) for key, value in features.items()})
        if identity in seen:
            union(group, seen[identity])
        else:
            seen[identity] = group
    groups = {}
    for index, row in enumerate(rows):
        if row["split"] == "train":
            groups.setdefault(find(row["group_id"]), []).append(index)
    if len(groups) < folds:
        raise ValueError("not enough independent training groups for requested folds")
    ordered = sorted(groups, key=lambda group: (
        -len(groups[group]), hashlib.sha256(_canonical([seed, group])).digest(),
    ))
    result = [[] for _ in range(folds)]
    for group in ordered:
        target = min(range(folds), key=lambda index: (len(result[index]), index))
        result[target].extend(groups[group])
    return result


def cross_validate(manifest, role, *, folds=5, seed=17, epochs=100):
    if (type(folds) is not int or not 2 <= folds <= 10 or type(seed) is not int or seed < 0
            or type(epochs) is not int or not 1 <= epochs <= 400):
        raise ValueError("invalid cross-validation parameters")
    rows, options, digest = _validated_rows(manifest, role)
    partitions = _folds(manifest["examples"], rows, folds, seed)
    train_indices = {index for partition in partitions for index in partition}
    measured = {}
    reports = []
    for fold, held_out in enumerate(partitions):
        fitting = [rows[index] for index in sorted(train_indices - set(held_out))
                   if rows[index]["label"] is not None]
        if len({row["label"] for row in fitting}) < 2:
            raise ValueError("each training fold needs at least two labels")
        bias, weights = _fit(fitting, options, seed=seed + fold, epochs=epochs)
        fold_cases = {}
        for index in held_out:
            row = rows[index]
            probabilities = _predict(row["features"], bias, weights, _legal_options(row, options), 1.0)
            prediction = max(probabilities, key=lambda key: (probabilities[key], key))
            case = {"expected": row["label"] or "ABSTAIN", "prediction": prediction,
                    "abstained": False, "confidence": probabilities[prediction]}
            fold_cases[str(index)] = case
        measured.update(fold_cases)
        reports.append({"fold": fold, "fit_count": len(fitting), "validation_count": len(held_out),
                        "metrics": _metrics(fold_cases)})
    return {"schema": "typed-decision-grouped-cv-v1", "role": role, "manifest_sha256": digest,
            "seed": seed, "epochs": epochs, "folds": reports, "metrics": _metrics(measured),
            "scope": "train_only_uncalibrated_forced_choice", "qualification": "not_assessed",
            "activation": "not_performed"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--role", required=True)
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--epochs", type=int, default=100)
    args = parser.parse_args(argv)
    manifest = _pinned_manifest(Path(args.manifest), args.manifest_sha256)
    result = cross_validate(manifest, args.role, folds=args.folds, seed=args.seed, epochs=args.epochs)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
