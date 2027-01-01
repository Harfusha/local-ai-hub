"""Paired, candidate-only Q5 retrieval measurement for an owned local encoder.

The caller supplies the resource-owning runtime adapter. No server is started
here and the resulting report cannot authorize activation.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
import statistics
import time
from typing import Any, Callable

from local_ai_hub.embedding_retrieval_eval import (
    evaluate_retrieval_vectors, parse_heldout_retrieval_dataset,
)
from local_ai_hub.nomic_contract import apply_nomic_prefix, truncate_and_normalize_vector
from tools.model_training.artifact_identity import sha256_file
from tools.model_training.export_nomic_q5 import MODEL_STORE, verify_nomic_q5_export
from tools.model_training.gguf_inspect import verify_gguf_quantization
from tools.model_training.nomic_holdout_isolation import verify_nomic_holdout_isolation

_SHA = re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class OwnedEncoder:
    """Identity and callback supplied by the separately admitted runtime owner."""
    artifact_sha256: str
    runtime_sha256: str
    device: str
    dimension: int
    encode: Callable[..., dict[str, Any]]
    admitted: Callable[[], bool]
    finish: Callable[[], None] | None = None
    hardware_sha256: str = ""

    def identity(self) -> dict[str, Any]:
        if (not _SHA.fullmatch(self.artifact_sha256) or not _SHA.fullmatch(self.runtime_sha256)
                or not _SHA.fullmatch(self.hardware_sha256)
                or self.device not in ("cpu", "cuda:0") or self.dimension not in (256, 768)
                or not callable(self.encode) or not callable(self.admitted)):
            raise ValueError("invalid owned encoder identity")
        return {"artifact_sha256": self.artifact_sha256, "runtime_sha256": self.runtime_sha256,
                "hardware_sha256": self.hardware_sha256, "device": self.device, "dimension": self.dimension}


def _measure(owner: OwnedEncoder, model: Path, dataset: dict) -> dict:
    identity = owner.identity()
    timings = []

    def encode(rows, *, query):
        vectors = []
        for start in range(0, len(rows), 16):
            batch = rows[start:start + 16]
            texts = [row["text"] for row in batch]
            if any(text.startswith(("search_query: ", "search_document: ")) for text in texts):
                raise ValueError("holdout inputs must not contain Nomic task prefixes")
            inputs = [apply_nomic_prefix(text, query=query) for text in texts]
            if owner.admitted() is not True:
                raise PermissionError("owned encoder admission required")
            start_ns = time.perf_counter_ns()
            result = owner.encode(model, inputs, query=query)
            elapsed_ms = (time.perf_counter_ns() - start_ns) / 1_000_000
            if owner.admitted() is not True:
                raise PermissionError("owned encoder admission withdrawn")
            if (type(result) is not dict or set(result) != {"identity", "vectors"}
                    or result["identity"] != identity or type(result["vectors"]) is not list
                    or len(result["vectors"]) != len(batch)):
                raise ValueError("owned encoder result identity or count mismatch")
            for vector in result["vectors"]:
                if (type(vector) is not list or len(vector) != owner.dimension
                        or any(type(v) not in (int, float) or not math.isfinite(v) for v in vector)):
                    raise ValueError("invalid owned encoder vector")
                vectors.append(truncate_and_normalize_vector(vector, 256))
            timings.append({"role": "query" if query else "document", "count": len(batch),
                            "elapsed_ms": elapsed_ms})
        return vectors

    documents, cases = dataset["documents"], dataset["cases"]
    doc_vectors = encode(documents, query=False)
    queries = encode(cases, query=True)
    result = evaluate_retrieval_vectors(
        documents, doc_vectors, cases, dict(zip((row["case_id"] for row in cases), queries, strict=True)))
    latency = {}
    for role in ("document", "query"):
        samples = sorted(t["elapsed_ms"] for t in timings if t["role"] == role)
        latency[role] = {"batch_count": len(samples), "p50_ms": statistics.median(samples),
                         "p95_ms": samples[math.ceil(0.95 * len(samples)) - 1]}
    report = {"identity": identity, "metrics": result["retrieval_metrics"],
              "metrics_by_language": result["retrieval_metrics_by_query_language"],
              "judgment_scope": result["retrieval_judgment_scope"],
              "batch_timings": timings, "latency_by_role": latency}
    if "retrieval_metrics_by_query_content_type" in result:
        report["metrics_by_content_type"] = result["retrieval_metrics_by_query_content_type"]
    return report


def _measure_and_release(owner: OwnedEncoder, model: Path, dataset: dict) -> dict:
    try:
        return _measure(owner, model, dataset)
    finally:
        if owner.finish is not None:
            owner.finish()


def measure_nomic_export(*, dataset_raw: bytes, export_dir: Path, manifest_sha256: str,
                         checkpoint_tree_sha256: str, baseline_path: Path, baseline_sha256: str,
                         training_manifest: Path, training_dataset: Path, training_receipt: Path,
                         holdout_provenance_raw: bytes, baseline: OwnedEncoder, candidate: OwnedEncoder,
                         model_store: Path = MODEL_STORE) -> dict:
    """Measure both artifacts on the same attested holdout. Never issues qualification."""
    dataset, dataset_sha256 = parse_heldout_retrieval_dataset(dataset_raw)
    manifest = verify_nomic_q5_export(directory=export_dir, manifest_sha256=manifest_sha256,
                                       checkpoint_tree_sha256=checkpoint_tree_sha256, model_store=model_store)
    isolation = verify_nomic_holdout_isolation(
        dataset=dataset, dataset_sha256=dataset_sha256, provenance_raw=holdout_provenance_raw,
        training_manifest=training_manifest, training_dataset=training_dataset,
        training_receipt=training_receipt, export_manifest=manifest)
    root = model_store.resolve(strict=True)
    baseline_path = baseline_path.resolve(strict=True)
    export_dir = export_dir.resolve(strict=True)
    if not baseline_path.is_relative_to(root) or baseline_path == root:
        raise ValueError("baseline must be in the canonical model store")
    candidate_path = export_dir / "model-Q5_K_M.gguf"
    if (not _SHA.fullmatch(baseline_sha256) or sha256_file(baseline_path) != baseline_sha256
            or baseline.artifact_sha256 != baseline_sha256
            or candidate.artifact_sha256 != manifest["gguf_sha256"]
            or baseline.device != candidate.device or baseline.runtime_sha256 != candidate.runtime_sha256
            or baseline.hardware_sha256 != candidate.hardware_sha256
            or baseline.dimension != candidate.dimension):
        raise ValueError("paired artifact or runtime identity mismatch")
    inspection = verify_gguf_quantization(baseline_path, "Q5_K_M")["metadata"]
    if (inspection.get("general.architecture") != "nomic-bert-moe"
            or inspection.get("nomic-bert-moe.embedding_length") != 768):
        raise ValueError("baseline is not a 768D Nomic MoE GGUF")
    baseline.identity()
    candidate.identity()
    before = _measure_and_release(baseline, baseline_path, dataset)
    after = _measure_and_release(candidate, candidate_path, dataset)
    if sha256_file(baseline_path) != baseline_sha256:
        raise ValueError("baseline changed during measurement")
    verify_nomic_q5_export(directory=export_dir, manifest_sha256=manifest_sha256,
                            checkpoint_tree_sha256=checkpoint_tree_sha256, model_store=model_store)
    return {"schema": "nomic_export_paired_measurement.v2", "dataset_sha256": dataset_sha256,
            "export_manifest_sha256": manifest_sha256, "checkpoint_tree_sha256": checkpoint_tree_sha256,
            "deployment_dimension": 256, "holdout_isolation": isolation,
            "document_count": len(dataset["documents"]),
            "query_counts_by_language": {language: sum(row["language"] == language for row in dataset["cases"])
                                         for language in sorted({row["language"] for row in dataset["cases"]})},
            "baseline": before, "candidate": after,
            "metric_deltas": {key: after["metrics"][key] - value for key, value in before["metrics"].items()
                              if key in after["metrics"]},
            "candidate_only": True, "qualification_receipt_issued": False, "activation_allowed": False}
