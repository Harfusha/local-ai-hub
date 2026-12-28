#!/usr/bin/env python3
"""Offline, candidate-only Czech/English retrieval smoke on one exact NPU route.

Uses an already cached, immutable Hugging Face model revision and the Hub's
qualified Windows snapshot loader. This is not a physical-device attestation, a
held-out retrieval qualification, or an activation/promotion receipt.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

# Paired semantic targets in each language, no customer/project data.
_DOCUMENTS = (
    ("calendar-en", "en", "The appointment calendar displays available time slots."),
    ("backup-en", "en", "Restore the database from an encrypted backup archive."),
    ("printer-en", "en", "The printer queue pauses documents when paper runs out."),
    ("calendar-cs", "cs", "Kalendář objednávek zobrazuje volné termíny."),
    ("backup-cs", "cs", "Obnovte databázi ze šifrovaného záložního archivu."),
    ("printer-cs", "cs", "Tisková fronta pozastaví dokumenty, když dojde papír."),
)
_QUERIES = (
    ("calendar-en", "en", "How do I find an available appointment?", "calendar"),
    ("backup-en", "en", "Recover data from a protected database copy.", "backup"),
    ("printer-en", "en", "Why are print jobs stopped without paper?", "printer"),
    ("calendar-cs", "cs", "Jak najdu volný termín návštěvy?", "calendar"),
    ("backup-cs", "cs", "Jak obnovit data ze zabezpečené kopie databáze?", "backup"),
    ("printer-cs", "cs", "Proč se úlohy netisknou, když chybí papír?", "printer"),
)
_MAX_SECONDS = 180.0
_NORM_TOLERANCE = 0.001


def _validate_target(model: str, revision: str, digest: str, device: str,
                     dimension: int, max_seq_length: int, weight_sha256: str | None) -> None:
    if (not isinstance(model, str) or len(model) > 160
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", model)
            or any(part.endswith(".") or ".." in part for part in model.split("/"))):
        raise ValueError("use an exact cached Hugging Face repository ID, not a local path or URL")
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("an immutable 40-character model revision is required")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("the independently recorded snapshot tree SHA-256 is required")
    if not isinstance(device, str) or not re.fullmatch(r"NPU(?:\.[0-9]+)?", device):
        raise ValueError("provide the exact reported OpenVINO NPU device, e.g. NPU or NPU.0")
    if type(dimension) is not int or not 1 <= dimension <= 4096:
        raise ValueError("embedding dimension must be between 1 and 4096")
    if type(max_seq_length) is not int or not 128 <= max_seq_length <= 8192:
        raise ValueError("max sequence length must be between 128 and 8192")
    if weight_sha256 is not None and (not isinstance(weight_sha256, str)
                                      or not re.fullmatch(r"[0-9a-f]{64}", weight_sha256)):
        raise ValueError("weight SHA-256 is invalid")
    if model == "Harfusha/local-ai-hub-bge-small-en-v1-5-code" and weight_sha256 is None:
        raise ValueError("the trained BGE checkpoint also requires its exact weight SHA-256")
    if model != "Harfusha/local-ai-hub-bge-small-en-v1-5-code" and weight_sha256 is not None:
        raise ValueError("separate weight verification is supported here only for the trained BGE; use the full tree digest")


def _batch_receipt(value: Any, *, model: str, revision: str, digest: str,
                   device: str, dimension: int, count: int,
                   expected_space: str | None) -> tuple[dict[str, Any], list[list[float]] | None]:
    fields = ("model", "backend", "device", "model_digest", "model_revision", "embedding_space_id",
              "embedding_dimension", "normalized", "degraded", "fallback", "computed",
              "cache_hits", "unique_computed", "batch_deduplicated")
    receipt: dict[str, Any] = {"status": "incomplete"}
    if not isinstance(value, dict):
        return receipt, None
    for key in fields:
        item = value.get(key)
        receipt[key] = item if type(item) in (str, int, bool) or item is None else None
    if (value.get("success") is not True or any(value.get(flag) is True for flag in (
            "timed_out", "cancelled", "outcome_unknown", "cleanup_unconfirmed"))):
        receipt["status"] = "request_failed_or_unknown"
        return receipt, None
    space = value.get("embedding_space_id")
    observed_revision = value.get("model_revision")
    if (value.get("model") != model or value.get("backend") != "openvino"
            or value.get("device") != device or value.get("model_digest") != digest
            or "model_revision" not in value or (observed_revision is not None and observed_revision != revision)
            or value.get("degraded") is not False or "fallback" not in value or value["fallback"] is not None
            or not isinstance(space, str) or not re.fullmatch(r"[0-9a-f]{64}", space)
            or (expected_space is not None and space != expected_space)):
        receipt["status"] = "route_or_space_mismatch"
        return receipt, None
    expected_counts = {"computed": count, "unique_computed": count, "cache_hits": 0, "batch_deduplicated": 0}
    if any(type(value.get(k)) is not int or value[k] != v for k, v in expected_counts.items()):
        receipt["status"] = "uncached_computation_unverified"
        return receipt, None
    vectors = value.get("embeddings")
    if (type(value.get("embedding_dimension")) is not int or value["embedding_dimension"] != dimension
            or value.get("normalized") is not True or not isinstance(vectors, list) or len(vectors) != count):
        receipt["status"] = "vector_inventory_invalid"
        return receipt, None
    try:
        for vector in vectors:
            if (not isinstance(vector, list) or len(vector) != dimension
                    or any(type(number) not in (int, float) or not math.isfinite(number) for number in vector)
                    or abs(math.hypot(*vector) - 1.0) > _NORM_TOLERANCE):
                receipt["status"] = "vector_inventory_invalid"
                return receipt, None
    except (OverflowError, TypeError, ValueError):
        receipt["status"] = "vector_inventory_invalid"
        return receipt, None
    receipt["status"] = "complete"
    return receipt, vectors


def run_smoke(embedder: Any, *, model: str, revision: str, digest: str, device: str,
              dimension: int, max_seq_length: int) -> dict[str, Any]:
    """Run each exact logical batch once; stop on an unverified receipt."""
    report: dict[str, Any] = {
        "schema": "embedding_npu_smoke.v1", "model": model, "configured_revision": revision,
        "snapshot_tree_sha256": digest, "requested_backend": "openvino", "requested_device": device,
        "expected_dimension": dimension, "requested_max_seq_length": max_seq_length,
        "cache_enabled": False, "norm_tolerance": _NORM_TOLERANCE,
        "synthetic_fixture_sha256": hashlib.sha256(json.dumps(
            [_DOCUMENTS, _QUERIES], ensure_ascii=False, separators=(",", ":"),
        ).encode("utf-8")).hexdigest(),
        "attempts": [], "expected_attempt_count": 2 + len(_QUERIES),
        "npu_runtime_evidence": False, "smoke_quality_pass": None, "retrieval": None,
        "qualification_receipt_issued": False, "activation_allowed": False,
        "interpretation": "Reported route and synthetic retrieval smoke only; not held-out or physical NPU attestation.",
    }
    space = None
    deadline = time.monotonic() + _MAX_SECONDS

    def request(ids: list[str], texts: list[str], *, query: bool, language: str) -> list[list[float]] | None:
        nonlocal space
        started = time.monotonic()
        remaining = deadline - started
        if remaining <= 0:
            report["status"] = "deadline_exceeded"
            return None
        try:
            result = embedder.encode_qualified(
                texts, query=query, language=language, expected_model_digest=digest,
                expected_backend="openvino", expected_device=device,
                wait_timeout_seconds=min(30.0, remaining),
            )
        except Exception as exc:
            receipt, vectors = {"status": "request_exception", "error_type": type(exc).__name__}, None
        else:
            receipt, vectors = _batch_receipt(
                result, model=model, revision=revision, digest=digest, device=device,
                dimension=dimension, count=len(texts), expected_space=space,
            )
        finished = time.monotonic()
        if finished >= deadline:
            receipt["status"], vectors = "deadline_exceeded", None
        receipt.update(purpose="query" if query else "document", language=language,
                       item_ids=ids, requested_count=len(texts), elapsed_ms=(finished-started)*1000)
        report["attempts"].append(receipt)
        if vectors is None:
            report["status"] = receipt["status"]
            return None
        space = receipt["embedding_space_id"]
        return vectors

    corpus: dict[str, list[float]] = {}
    for language in ("en", "cs"):
        batch = [row for row in _DOCUMENTS if row[1] == language]
        ids = [row[0] for row in batch]
        vectors = request(ids, [row[2] for row in batch], query=False, language=language)
        if vectors is None:
            return report
        corpus.update(zip(ids, vectors, strict=True))
    cases = []
    corpus_norms = {doc: math.hypot(*vector) for doc, vector in corpus.items()}
    for case_id, language, text, target in _QUERIES:
        vectors = request([case_id], [text], query=True, language=language)
        if vectors is None:
            return report
        vector = vectors[0]
        norm = math.hypot(*vector)
        ranked = sorted(corpus, key=lambda doc: (
            -math.fsum(a*b for a, b in zip(vector, corpus[doc], strict=True))/(norm*corpus_norms[doc]), doc))
        relevant = {target + "-en", target + "-cs"}
        cases.append({"case_id": case_id, "language": language, "ranked_document_ids": ranked,
                      "top1_hit": ranked[0] in relevant,
                      "recall_at_2": len(set(ranked[:2]) & relevant)/len(relevant)})
    by_language = {}
    for language in ("en", "cs"):
        rows = [row for row in cases if row["language"] == language]
        by_language[language] = {
            "cases": len(rows), "top1_hits": sum(row["top1_hit"] for row in rows),
            "mean_recall_at_2": sum(row["recall_at_2"] for row in rows)/len(rows),
        }
    report.update(
        status="complete", npu_runtime_evidence=True, embedding_space_id=space,
        retrieval={"cases": cases, "by_language": by_language},
        smoke_quality_pass=all(row["top1_hit"] and row["recall_at_2"] == 1.0 for row in cases),
    )
    return report


def run_benchmark(*, model: str, revision: str, digest: str, device: str,
                  dimension: int, max_seq_length: int, weight_sha256: str | None = None) -> dict[str, Any]:
    _validate_target(model, revision, digest, device, dimension, max_seq_length, weight_sha256)
    if any(os.environ.get(key) != "1" for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")):
        raise ValueError("run through the CLI to force model loading offline")
    from local_ai_hub.embedding_contracts import _E5_MODEL, _E5_REVISION
    from local_ai_hub.embeddings import EmbeddingModel, embedding_runtime_identity

    # The current Hub supplies versioned E5 query/passage prompts only for
    # this exact revision. Do not silently measure an unprefixed E5.
    if model == _E5_MODEL and revision != _E5_REVISION:
        raise ValueError("the current E5 retrieval input protocol requires its pinned revision")
    runtime = embedding_runtime_identity("openvino", device)
    if not runtime:
        raise ValueError("required embedding runtime metadata is unavailable")
    with tempfile.TemporaryDirectory(prefix="lah-embedding-npu-smoke-") as state:
        models = {
            "embedding": model, "embedding_revision": revision, "embedding_backend": "openvino",
            "embedding_device": device, "embedding_dimension": dimension, "allow_hf_downloads": False,
        }
        if weight_sha256 is not None:
            models["embedding_sha256"] = weight_sha256
        config = {
            "models": models, "features": {"rag": True}, "server": {"state_dir": state},
            "cache": {"embeddings": False},
            "openvino": {"enabled": True, "cpu_fallback": False, "cache_dir": str(Path(state) / "ov-cache")},
            "cpu_retrieval": {"embedding_trust_remote_code": False, "embedding_max_seq_length": max_seq_length,
                              "embedding_batch_size": 3},
        }
        embedder = EmbeddingModel(config)
        try:
            report = run_smoke(embedder, model=model, revision=revision, digest=digest, device=device,
                               dimension=dimension, max_seq_length=max_seq_length)
        finally:
            if embedder.close() is not True:
                raise RuntimeError("benchmark embedding cleanup was not confirmed")
    report.update(runtime=runtime, cleanup_confirmed=True, isolated_state=True,
                  verified_weight_sha256=weight_sha256 if report["npu_runtime_evidence"] else None,
                  logical_document_batch_size=3)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="already cached exact Hugging Face repository ID")
    parser.add_argument("--model-revision", required=True)
    parser.add_argument("--snapshot-sha256", required=True, help="independently recorded snapshot tree digest")
    parser.add_argument("--weight-sha256", help="additionally required for the Hub-trained BGE")
    parser.add_argument("--device", required=True, help="exact reported NPU device, e.g. NPU.0")
    parser.add_argument("--dimension", type=int, required=True)
    parser.add_argument("--max-seq-length", type=int, required=True)
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    try:
        report = run_benchmark(model=args.model, revision=args.model_revision, digest=args.snapshot_sha256,
                               device=args.device, dimension=args.dimension, max_seq_length=args.max_seq_length,
                               weight_sha256=args.weight_sha256)
    except Exception as exc:
        print(json.dumps({"schema": "embedding_npu_smoke.v1", "status": "failed",
                          "error_type": type(exc).__name__, "error": str(exc),
                          "npu_runtime_evidence": False, "qualification_receipt_issued": False,
                          "activation_allowed": False}, ensure_ascii=False))
        return 2
    print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))
    return 0 if report["npu_runtime_evidence"] and report["smoke_quality_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
