"""Select a CPU decision candidate on development data only."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import statistics
import time

from local_ai_hub.classical_decisions import LinearDecisionModel
from local_ai_hub.tfidf_decisions import qualification_features
from .train_decision_classical import _canonical, _validated_rows


def select(manifest, role, candidates, limits):
    digest = manifest.get("sha256")
    if hashlib.sha256(_canonical({k: v for k, v in manifest.items() if k != "sha256"})).hexdigest() != digest:
        raise ValueError("manifest digest mismatch")
    for key in ("min_macro_f1", "min_coverage", "max_false_accept_rate"):
        value = limits.get(key)
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError(f"{key} must be in [0, 1]")
    max_p95 = limits.get("max_p95_predict_ms")
    if max_p95 is not None and (type(max_p95) not in (int, float) or not math.isfinite(max_p95) or max_p95 <= 0):
        raise ValueError("max_p95_predict_ms must be positive and finite")
    max_path_p95 = limits.get("max_p95_decision_path_ms")
    if max_path_p95 is not None and (type(max_path_p95) not in (int, float) or not math.isfinite(max_path_p95) or max_path_p95 <= 0):
        raise ValueError("max_p95_decision_path_ms must be positive and finite")
    validated, options, _ = _validated_rows(manifest, role)
    labels = {row["record_id"]: item["label"] if item["label"] is not None else "ABSTAIN"
              for row, item in zip(manifest["examples"], validated, strict=True)}
    rows = [row for row in manifest["examples"] if row["split"] == "dev"]
    if not rows or manifest.get("task_type") != role:
        raise ValueError("matching development split required")
    from .teacher_evidence_identity import validate_teacher_evidence_identity
    results = []
    evidence_binding = None
    for item in candidates:
        path = Path(item["artifact"])
        with path.open("rb") as stream:
            raw = stream.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError("candidate artifact exceeds size limit")
        digest_artifact = hashlib.sha256(raw).hexdigest()
        receipt = json.loads(Path(item["training"]).read_text(encoding="utf-8"))
        if (receipt.get("role") != role or receipt.get("dataset_manifest_sha256") != digest
                or receipt.get("artifact_sha256") != digest_artifact or receipt.get("qualification") != "training_only_not_qualified"):
            raise ValueError("candidate training receipt mismatch")
        identity = validate_teacher_evidence_identity(receipt.get("teacher_evidence_identity"), receipt.get("data_class"))
        binding = (receipt["data_class"], identity)
        if evidence_binding is None:
            evidence_binding = binding
        elif binding != evidence_binding:
            raise ValueError("candidate teacher evidence mismatch")
        model = LinearDecisionModel.from_dict(json.loads(raw))
        if model.role != role or set(model.options) != set(options) or len(model.options) != len(options):
            raise ValueError("candidate role or options mismatch")
        confusion = {label: dict.fromkeys([*options, "ABSTAIN"], 0) for label in [*options, "ABSTAIN"]}
        timings = []
        path_timings = []
        for row in rows:
            sample = row["sample"]
            if role not in row["task_types"]:
                raise ValueError("invalid development example contract")
            path_start = time.perf_counter_ns()
            features = qualification_features(model, sample)
            start = time.perf_counter_ns()
            prediction = model.predict(features, sample["allowed_options"]).suggestion or "ABSTAIN"
            end = time.perf_counter_ns()
            timings.append((end - start) / 1_000_000)
            path_timings.append((end - path_start) / 1_000_000)
            confusion[labels[row["record_id"]]][prediction] += 1
        accepted = sum(sum(row.values()) - row["ABSTAIN"] for row in confusion.values())
        correct = sum(confusion[label][label] for label in options)
        f1 = []
        for label in options:
            tp = confusion[label][label]
            fp = sum(confusion[other][label] for other in confusion if other != label)
            fn = sum(confusion[label].values()) - tp
            f1.append(2 * tp / max(1, 2 * tp + fp + fn))
        metrics = {"macro_f1": statistics.mean(f1), "coverage": accepted / len(rows),
                   "false_accept_rate": (accepted - correct) / len(rows),
                   "p95_predict_ms": sorted(timings)[math.ceil(.95 * len(timings)) - 1],
                   "p50_decision_path_ms": statistics.median(path_timings),
                   "p95_decision_path_ms": sorted(path_timings)[math.ceil(.95 * len(path_timings)) - 1]}
        passed = (metrics["macro_f1"] >= limits["min_macro_f1"] and metrics["coverage"] >= limits["min_coverage"]
                  and metrics["false_accept_rate"] <= limits["max_false_accept_rate"]
                  and (max_p95 is None or metrics["p95_predict_ms"] <= max_p95)
                  and (max_path_p95 is None or metrics["p95_decision_path_ms"] <= max_path_p95))
        results.append({"artifact_sha256": digest_artifact, "metrics": metrics, "passed": passed})
    eligible = [index for index, result in enumerate(results) if result["passed"]]
    winner = max(eligible, key=lambda i: (results[i]["metrics"]["macro_f1"], results[i]["metrics"]["coverage"],
                                         -results[i]["metrics"]["false_accept_rate"], -i)) if eligible else None
    return {"role": role, "dataset_manifest_sha256": digest, "split": "dev", "results": results,
            "data_class": evidence_binding[0] if evidence_binding else None,
            "teacher_evidence_identity": evidence_binding[1] if evidence_binding else None,
            "selected_index": winner, "qualification": "not_performed", "activation": "not_performed"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True, help="JSON with role, candidates and limits")
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    candidates = [{key: args.config.parent / value for key, value in item.items()} for item in config["candidates"]]
    print(json.dumps(select(json.loads(args.manifest.read_text(encoding="utf-8")), config["role"],
                            candidates, config["limits"]), allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
