"""Measure an unactivated CPU candidate against a validated manifest split."""
import argparse
import hashlib
import json
from pathlib import Path
import time

from local_ai_hub.classical_decisions import LinearDecisionModel
from local_ai_hub.tfidf_decisions import qualification_features
from .qualification import measure_cpu_inference
from .train_decision_classical import _canonical, _validated_rows


def benchmark_candidate(manifest: dict, role: str, artifact: Path, receipt: dict,
                        *, split: str = "dev", iterations: int = 1000) -> dict:
    if split not in {"dev", "test"} or type(iterations) is not int or not 1 <= iterations <= 100_000:
        raise ValueError("use dev/test and 1..100000 iterations")
    digest = hashlib.sha256(_canonical({k: v for k, v in manifest.items() if k != "sha256"})).hexdigest()
    if manifest.get("sha256") != digest:
        raise ValueError("manifest digest mismatch")
    _, options, _ = _validated_rows(manifest, role)
    with artifact.open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("decision artifact exceeds size limit")
    artifact_hash = hashlib.sha256(raw).hexdigest()
    if (receipt.get("role") != role or receipt.get("dataset_manifest_sha256") != digest
            or receipt.get("artifact_sha256") != artifact_hash
            or receipt.get("qualification") != "training_only_not_qualified"):
        raise ValueError("candidate training receipt mismatch")
    rows = [r["sample"] for r in manifest["examples"] if r["split"] == split]
    if not rows:
        raise ValueError("empty benchmark split")
    start = time.perf_counter_ns()
    model = LinearDecisionModel.from_dict(json.loads(raw))
    if model.role != role or set(model.options) != set(options) or len(model.options) != len(options):
        raise ValueError("artifact role or options differ from manifest")

    def predict(sample):
        return model.predict(qualification_features(model, sample), sample["allowed_options"])

    predict(rows[0])
    cold_ms = (time.perf_counter_ns() - start) / 1_000_000
    cpu_start = time.process_time()
    metrics = measure_cpu_inference(predict, (rows[i % len(rows)] for i in range(iterations)), warmups=2)
    return {"role": role, "split": split, "dataset_manifest_sha256": digest,
            "artifact_sha256": artifact_hash, "cold_construct_predict_ms": cold_ms,
            "cpu_seconds": time.process_time() - cpu_start, "inference": metrics,
            "qualification": "not_assessed", "activation": "not_performed"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "artifact", "receipt"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--role", required=True)
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--iterations", type=int, default=1000)
    args = parser.parse_args()
    read = lambda path: json.loads(path.read_text(encoding="utf-8"))
    print(json.dumps(benchmark_candidate(read(args.manifest), args.role, args.artifact, read(args.receipt),
                                         split=args.split, iterations=args.iterations), allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
