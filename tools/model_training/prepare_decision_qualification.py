"""Prepare paired CPU evidence from an approved decision manifest and two artifacts.

Run with python -m tools.model_training.prepare_decision_qualification --help.
The output directory must be new. Pass the resulting qualification-input.json to
tools.model_training.qualification. Evidence remains unverified until separately
reviewed and bound. Use an untouched holdout for both models.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import time

from local_ai_hub.classical_decisions import LinearDecisionModel
from local_ai_hub.tfidf_decisions import qualification_features
from .qualification import validate_splits
from .train_decision_classical import _validated_rows


def prepare(manifest: dict, role: str, baseline: Path, candidate: Path, output: Path,
            thresholds: dict) -> Path:
    validated, options, _ = _validated_rows(manifest, role)
    examples = manifest["examples"]
    labels = {row["record_id"]: item["label"] if item["label"] is not None else "ABSTAIN"
              for row, item in zip(examples, validated, strict=True)}
    versions = {row["sample"]["contract_version"] for row in examples}
    if len(versions) != 1:
        raise ValueError("qualification requires one contract version")
    models = {}
    for name, path in (("baseline", baseline), ("candidate", candidate)):
        if path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("decision artifact exceeds size limit")
        raw = path.read_bytes()
        model = LinearDecisionModel.from_dict(json.loads(raw))
        if model.role != role or set(model.options) != set(options) or len(model.options) != len(options):
            raise ValueError("artifact role or options differ from manifest")
        models[name] = (model, hashlib.sha256(raw).hexdigest())
    output.mkdir(parents=True, exist_ok=False)
    splits = {}
    for split in ("train", "dev", "test"):
        path = output / f"{split}.jsonl"
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            for row in examples:
                if row["split"] == split:
                    stream.write(json.dumps({"id": row["record_id"], "group_id": row["group_id"],
                                             "label": labels[row["record_id"]]},
                                            ensure_ascii=False, allow_nan=False) + "\n")
        splits[split] = path
    digest = validate_splits(splits)["sha256"]
    config = {"role": role, "contract_version": versions.pop(), "legal_options": options,
              "splits": {key: path.name for key, path in splits.items()}, "thresholds": thresholds}
    for name, (model, artifact_hash) in models.items():
        cases = []
        for row in examples:
            if row["split"] != "test":
                continue
            start = time.perf_counter_ns()
            prediction = model.predict(qualification_features(model, row["sample"]), row["sample"]["allowed_options"])
            elapsed = (time.perf_counter_ns() - start) / 1_000_000
            cases.append({"id": row["record_id"], "expected": labels[row["record_id"]],
                          "prediction": prediction.suggestion, "confidence": prediction.probability,
                          "abstained": prediction.suggestion is None, "latency_ms": elapsed})
        config[name] = {"model": {"name": role, "revision": artifact_hash, "artifact_sha256": artifact_hash},
                        "dataset_sha256": digest, "cases": cases}
    target = output / "qualification-input.json"
    with target.open("x", encoding="utf-8") as stream:
        json.dump(config, stream, ensure_ascii=False, allow_nan=False, indent=2)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "baseline", "candidate", "thresholds", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--role", required=True)
    args = parser.parse_args()
    print(prepare(json.loads(args.manifest.read_text(encoding="utf-8")), args.role,
                  args.baseline, args.candidate, args.output,
                  json.loads(args.thresholds.read_text(encoding="utf-8"))))


if __name__ == "__main__":
    main()
