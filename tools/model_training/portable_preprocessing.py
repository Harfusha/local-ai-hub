"""Synthetic-only CPU smoke trainer for grounded preprocessing exports.

Learns a multinomial classifier over complete JSON outputs. This deliberately
cannot generate new source-grounded cards and is never a deployment artifact.
"""
from collections import Counter
import hashlib
import json
import math
import re
from typing import Mapping

from .pipeline_export import export_preprocessing_sft_rows, validate_preprocessing_data_class

_TOKEN = re.compile(r"\w+", re.UNICODE)
_RECIPE = {"algorithm": "multinomial-json-label-v1", "alpha": 1.0, "data_class": "synthetic-fixture"}


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _tokens(source):
    if type(source) is not str or len(source) > 65536:
        raise ValueError("synthetic source must be bounded text")
    return Counter(_TOKEN.findall(source.casefold()))


def _label(value):
    if type(value) is not str:
        raise ValueError("synthetic output must be JSON text")
    parsed = json.loads(value)
    if type(parsed) is not dict:
        raise ValueError("synthetic output must be a JSON object")
    return _canonical(parsed)


def train_synthetic_preprocessing(manifest: Mapping) -> dict:
    """Fit on train only; evaluate untouched dev/test. No runtime export."""
    validate_preprocessing_data_class(manifest, "synthetic-fixture")
    splits = export_preprocessing_sft_rows(manifest)
    if sum(map(len, splits.values())) > 2048:
        raise ValueError("synthetic smoke exceeds row limit")
    documents, words, vocabulary = Counter(), {}, set()
    for row in splits["train"]:
        label = _label(row["messages"][-1]["content"])
        tokens = _tokens(row["source_text"])
        documents[label] += 1
        words.setdefault(label, Counter()).update(tokens)
        vocabulary.update(tokens)
    if not documents or len(vocabulary) > 8192:
        raise ValueError("invalid synthetic training vocabulary")
    labels = sorted(documents)
    total = sum(documents.values())
    vocab_size = max(1, len(vocabulary))
    totals = {label: sum(words[label].values()) for label in labels}
    majority = min(labels, key=lambda label: (-documents[label], label))

    def predict(source):
        tokens = _tokens(source)
        def score(label):
            denominator = totals[label] + vocab_size
            return math.log(documents[label] / total) + sum(
                count * math.log((words[label][token] + 1) / denominator)
                for token, count in tokens.items() if token in vocabulary
            )
        return min(labels, key=lambda label: (-score(label), label))

    metrics = {}
    for split in ("dev", "test"):
        expected = [_label(row["expected"]) for row in splits[split]]
        predicted = [predict(row["source_text"]) for row in splits[split]]
        metrics[split] = {
            "count": len(expected),
            "exact_match": sum(a == b for a, b in zip(expected, predicted)) / len(expected),
            "majority_exact_match": sum(a == majority for a in expected) / len(expected),
        }
    artifact = {"recipe": _RECIPE, "manifest_sha256": manifest["sha256"],
                "documents": dict(documents), "token_counts": {k: dict(v) for k, v in words.items()}}
    return {"artifact": artifact, "artifact_sha256": _digest(artifact), "metrics": metrics,
            "qualification": "not_assessed", "deployable": False}


def orchestrator_adapter(manifest: Mapping):
    """Bind a synthetic smoke job to a private snapshot of its manifest."""
    from copy import deepcopy

    snapshot = deepcopy(dict(manifest))
    validate_preprocessing_data_class(snapshot, "synthetic-fixture")
    expected = snapshot["sha256"]

    def run(job: Mapping):
        if job.get("manifest_sha256") != expected:
            raise ValueError("job manifest digest differs from bound synthetic fixture")
        if job.get("recipe") != {"trainer": "portable_preprocessing_smoke"}:
            raise ValueError("job recipe does not select portable preprocessing smoke")
        result = train_synthetic_preprocessing(snapshot)
        return {
            "trainer": "portable_preprocessing_smoke",
            "dataset_manifest_sha256": expected,
            "recipe_sha256": _digest(_RECIPE),
            "output_sha256": result["artifact_sha256"],
            "metrics": result["metrics"],
            "qualification": "not_assessed",
            "runtime_eligible": False,
            "synthetic_only": True,
        }

    return run


def main(argv=None):
    import argparse
    from pathlib import Path
    from .train_decision_classical import _write_once

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--manifest-file-sha256", required=True)
    parser.add_argument("--output", type=Path, help="New local smoke artifact and report file")
    args = parser.parse_args(argv)
    with args.manifest.open("rb") as stream:
        raw = stream.read(16 * 1024 * 1024 + 1)
    if len(raw) > 16 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != args.manifest_file_sha256:
        parser.error("manifest file size or SHA-256 mismatch")
    result = train_synthetic_preprocessing(json.loads(raw))
    if args.output:
        _write_once(args.output, result, max_bytes=8 * 1024 * 1024)
    print(_canonical({key: value for key, value in result.items() if key != "artifact"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
