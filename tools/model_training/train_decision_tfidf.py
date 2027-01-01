"""Train an optional CPU TF-IDF logistic candidate on approved text examples.

Run with python -m tools.model_training.train_decision_tfidf --help.
Examples need input.text alongside typed features. Personal capture adds it only
when training_capture.decision_text_enabled is explicitly true and the existing
personal scope checks pass. Text comes from task_input and context_excerpt only.
Keep the artifact local until paired qualification and operator review.
"""
import argparse
from collections import Counter
import json
import math
from pathlib import Path

from local_ai_hub.tfidf_decisions import FORMAT, terms, vectorize
from .train_decision_classical import (_canonical, _sha256, _validated_rows, _fit, _dev_thresholds,
                                       _metrics, _calibration_metrics, _grouped_regularization, write_artifact, write_report)


def _test_metrics(rows, bias, weights, options, temperature, minimum, margin):
    return _metrics(rows, bias, weights, options, temperature, minimum, margin, abstain_empty=True)


def _fit_idf(texts):
    frequency = Counter()
    count = 0
    for text in texts:
        frequency.update(set(terms(text)))
        count += 1
    vocabulary = sorted(frequency, key=lambda term: (-frequency[term], term))[:1024]
    return {term: 1 + math.log((1 + count) / (1 + frequency[term])) for term in vocabulary}


def _text_fold(fit, held):
    idf = _fit_idf(row["text"] for row in fit)
    def transform(rows):
        return [{**row, "features": vectorize(row["text"], idf)} for row in rows]
    return transform(fit), transform(held)


def train(manifest, role, seed=17, *, evaluate_test=True, teacher_quality=None):
    if type(seed) is not int or seed < 0:
        raise ValueError("seed must be non-negative")
    from .decision_training_admission import decision_training_admission
    data_class = decision_training_admission(manifest, role, teacher_quality)
    from tools.model_training.teacher_evidence_identity import teacher_evidence_identity
    teacher_evidence = teacher_evidence_identity(teacher_quality, data_class)
    rows, options, digest = _validated_rows(manifest, role)
    documents = [row["sample"]["input"].get("text") for row in manifest["examples"]]
    seen = {}
    for row, text in zip(rows, documents, strict=True):
        tokens = terms(text)
        identity = tuple(tokens)
        previous = seen.setdefault(identity, row["split"])
        if previous != row["split"]:
            raise ValueError("identical normalized text crosses dataset splits")
    idf = _fit_idf(text for row, text in zip(rows, documents, strict=True) if row["split"] == "train")
    if not idf:
        raise ValueError("training text has no vocabulary")
    for row, text in zip(rows, documents, strict=True):
        row["text"] = text
        row["features"] = vectorize(text, idf)
    splits = {name: [row for row in rows if row["split"] == name] for name in ("train", "dev", "test")}
    l2, grouped_validation = _grouped_regularization(splits["train"], options, seed, fold_transform=_text_fold)
    weighting = grouped_validation.get("selected_class_weighting", "inverse_frequency")
    rate = grouped_validation.get("selected_learning_rate", 0.15)
    bias, weights = _fit([row for row in splits["train"] if row["label"] is not None], options,
                         seed=seed, l2=l2, learning_rate=rate, class_weighting=weighting)
    known_dev = [row for row in splits["dev"] if row["features"]]
    if not known_dev:
        raise ValueError("development split has no known vocabulary")
    temperature, minimum, dev = _dev_thresholds(known_dev, bias, weights, options)
    dev_metrics = _metrics(splits["dev"], bias, weights, options, temperature, minimum,
                           dev["min_margin"], abstain_empty=True)
    dev = {**dev, "dev_coverage": dev_metrics["coverage"],
           "dev_selective_accuracy": dev_metrics["selective_accuracy"],
           "dev_known_vocabulary_fraction": len(known_dev) / len(splits["dev"])}
    linear = {"format": "local-ai-hub-linear-decision-v1", "role": role, "options": options,
              "bias": bias, "weights": weights, "temperature": temperature,
              "min_probability": minimum, "min_margin": dev["min_margin"]}
    artifact = {"format": FORMAT, "linear": linear, "idf": idf}
    report = {"schema_version": 1, "data_class": data_class, "teacher_evidence_identity": teacher_evidence, "role": role, "dataset_manifest_sha256": digest,
              "recipe": {"algorithm": "tfidf-sparse-multinomial-logistic-sgd", "vocabulary_limit": 1024,
                         "epochs": 400, "learning_rate": rate, "l2": l2, "class_weighting": weighting},
              "grouped_validation": grouped_validation,
              "seed": seed, "split_counts": {k: len(v) for k, v in splits.items()},
              "group_counts": {k: len({r["group_id"] for r in v}) for k, v in splits.items()},
              "dev_tuning": {"temperature": temperature, **dev},
              "test": _test_metrics(splits["test"], bias, weights, options, temperature, minimum, dev["min_margin"]) if evaluate_test else None,
              "test_calibration": _calibration_metrics(splits["test"], bias, weights, options, temperature,
                                                        abstain_empty=True) if evaluate_test else None,
              "artifact_sha256": _sha256(_canonical(artifact)),
              "qualification": "training_only_not_qualified", "activation": "not_performed"}
    return artifact, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "artifact", "report"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--role", required=True)
    parser.add_argument("--seed", type=int, default=17)
    args = parser.parse_args()
    artifact, report = train(json.loads(args.manifest.read_text(encoding="utf-8")), args.role, args.seed)
    report["artifact_sha256"] = write_artifact(args.artifact, artifact)
    write_report(args.report, report)


if __name__ == "__main__":
    main()
