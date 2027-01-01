"""Compare pinned Decision artifacts on development rows without activation."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import time

from local_ai_hub.classical_decisions import LinearDecisionModel
from local_ai_hub.tfidf_decisions import qualification_features
from .benchmark_decision_runtime import _process_memory
from .qualification import _metrics, measure_cpu_inference
from .train_decision_classical import _validated_rows
from .training_preflight import _pinned_manifest

_SHA = re.compile(r"[0-9a-f]{64}\Z")


def _load_model(path: Path, expected: str, role: str, options: list[str]):
    if not isinstance(expected, str) or not _SHA.fullmatch(expected) or not path.is_absolute():
        raise ValueError("absolute artifact path and exact SHA-256 required")
    if path.is_symlink() or not path.is_file():
        raise ValueError("regular artifact required")
    with path.open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("artifact identity mismatch")
    model = LinearDecisionModel.from_dict(json.loads(raw))
    if model.role != role or set(model.options) != set(options) or len(model.options) != len(options):
        raise ValueError("artifact role or options differ from manifest")
    return model


def confusion_matrix(cases: dict, options: list[str]) -> dict:
    """Count expected versus predicted labels, including explicit abstentions."""
    labels = [*options, "ABSTAIN"]
    matrix = {label: dict.fromkeys(labels, 0) for label in labels}
    for case in cases.values():
        expected = case["expected"]
        predicted = "ABSTAIN" if case["abstained"] else case["prediction"]
        if expected not in matrix or predicted not in matrix:
            raise ValueError("shadow case has an invalid label")
        matrix[expected][predicted] += 1
    return matrix


def benchmark_shadow(manifest: Path, manifest_sha256: str, role: str, *,
                     baseline: Path, baseline_sha256: str, candidate: Path,
                     candidate_sha256: str, repetitions: int = 1) -> dict:
    """Measure identical development inputs. Never predict on the test split."""
    if type(repetitions) is not int or not 1 <= repetitions <= 100:
        raise ValueError("repetitions must be in 1..100")
    data = _pinned_manifest(Path(manifest), manifest_sha256)
    rows, options, identity = _validated_rows(data, role)
    cases = [(row, item) for row, item in zip(data["examples"], rows, strict=True) if item["split"] == "dev"]
    if not cases or len(cases) * repetitions > 100_000:
        raise ValueError("development benchmark exceeds bounds or has no rows")
    versions = {row["sample"]["contract_version"] for row, _ in cases}
    if len(versions) != 1:
        raise ValueError("one decision contract version required")
    results = {}
    for arm, path, digest in (("baseline", Path(baseline), baseline_sha256),
                              ("candidate", Path(candidate), candidate_sha256)):
        before = _process_memory()
        start = time.perf_counter_ns()
        model = _load_model(path, digest, role, options)

        def predict(case):
            sample = case[0]["sample"]
            return model.predict(qualification_features(model, sample), sample["allowed_options"])

        predict(cases[0])
        cold_ms = (time.perf_counter_ns() - start) / 1_000_000
        after_cold = _process_memory()
        measured = {}
        for row, item in cases:
            prediction = predict((row, item))
            measured[row["record_id"]] = {
                "expected": item["label"] if item["label"] is not None else "ABSTAIN",
                "prediction": prediction.suggestion, "abstained": prediction.suggestion is None,
                "confidence": prediction.probability,
            }
        cpu_start = time.process_time()
        timings = measure_cpu_inference(predict, cases * repetitions, warmups=0)
        cpu_seconds = time.process_time() - cpu_start
        results[arm] = {"artifact_sha256": digest, "quality": _metrics(measured),
                        "confusion_matrix": confusion_matrix(measured, options),
                        "cold_load_and_predict_ms": cold_ms, "warm": timings,
                        "cpu_seconds": cpu_seconds,
                        "process_memory": {"before": before, "after_cold": after_cold,
                                           "after_warm": _process_memory()}}
    return {"schema": "decision-shadow-development-v2", "role": role, "contract_version": versions.pop(),
            "manifest_sha256": identity, "split": "dev", "repetitions": repetitions,
            "arms": results, "qualification": "not_assessed", "activation": "not_performed",
            "memory_scope": "whole_process_lifetime_peak_not_model_exclusive"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "baseline", "candidate"):
        parser.add_argument("--" + name, type=Path, required=True)
        parser.add_argument("--" + name + "-sha256", required=True)
    parser.add_argument("--role", required=True)
    parser.add_argument("--repetitions", type=int, default=1)
    args = parser.parse_args(argv)
    try:
        result = benchmark_shadow(args.manifest, args.manifest_sha256, args.role,
                                  baseline=args.baseline, baseline_sha256=args.baseline_sha256,
                                  candidate=args.candidate, candidate_sha256=args.candidate_sha256,
                                  repetitions=args.repetitions)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "rejected", "error_type": type(exc).__name__}))
        return 2
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
