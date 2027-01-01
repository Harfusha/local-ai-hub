"""Nomic Embed Text v2 MoE Matryoshka (256d) training and multi-HW export planner.

Enforces:
- Verified, licensed, synthetic, or explicitly approved label sources only
  (runtime self-ranking/pseudo-labels are rejected).
- Strict pairwise disjointness across train/validation/holdout partitions by
  project group_id, query_group_id, normalized query text, and source SHA-256.
- Official Nomic task prefixes (``search_query: `` / ``search_document: ``)
  and Matryoshka contrastive InfoNCE loss across (128, 256, 512, 768) with
  primary deployment dimension 256.
- Single checkpoint core with verified per-hardware export specifications:
  CUDA GGUF is explicitly NOT treated as an NPU format.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from local_ai_hub.nomic_contract import (  # noqa: E402
    NOMIC_V2_MOE_BASE_DIMENSION,
    NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
    NOMIC_V2_MOE_MODEL,
    NOMIC_V2_MOE_SUPPORTED_DIMS,
    apply_nomic_prefix,
    is_nomic_v2_moe_model,
    per_hardware_export_matrix,
    validate_nomic_embedding_dim,
)

ALLOWED_LABEL_SOURCES = frozenset({
    "synthetic_verified",
    "licensed_public_qrels",
    "source_anchored_ast",
    "human_reviewed",
    "operator_approved",
})
DEFAULT_MATRYOSHKA_DIMS: tuple[int, ...] = (128, 256, 512, 768)
_MAX_SPLIT_SHINGLES = 1_000_000
_MAX_SPLIT_COMPARISONS = 250_000
_MAX_SPLIT_TEXT_CHARS = 32_768
_MAX_TOTAL_SPLIT_TEXT_CHARS = 1_000_000
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_MODEL_REVISION_RE = re.compile(r"^[0-9a-f]{40}$")


def _norm_text(text: str) -> str:
    return " ".join(str(text).casefold().split())


def _text_sha256(text: str) -> str:
    return hashlib.sha256(_norm_text(text).encode("utf-8")).hexdigest()


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def _seal_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    body = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    return {**body, "manifest_sha256": hashlib.sha256(_canonical(body)).hexdigest()}


def _write_manifest_once(path: str | Path, raw: bytes) -> str:
    target = Path(path).expanduser()
    for candidate in (target, *target.parents):
        if candidate.is_symlink() or (
                hasattr(candidate, "is_junction") and candidate.is_junction()):
            raise ValueError("manifest output path cannot cross a symlink or junction")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.read_bytes() != raw:
            raise FileExistsError(f"existing manifest differs from requested content: {target.name}")
        return hashlib.sha256(raw).hexdigest()

    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, target)
        except FileExistsError:
            if target.is_symlink() or target.read_bytes() != raw:
                raise FileExistsError(f"existing manifest differs from requested content: {target.name}")
        return hashlib.sha256(raw).hexdigest()
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _char_shingles(text: str) -> set[str]:
    normalized = _norm_text(text)
    if len(normalized) > _MAX_SPLIT_SHINGLES + 3:
        raise ValueError("Nomic split duplicate scan exceeds bounded shingle limit")
    return {normalized[index:index + 4] for index in range(max(0, len(normalized) - 3))}


def validate_nomic_triplet_row(row: Mapping[str, Any], *, index: int = 0) -> dict[str, Any]:
    """Validate one curated Nomic training triplet with hard negatives."""
    required = (
        "triplet_id", "split", "query", "positive", "negative",
        "group_id", "negative_group_id", "query_group_id",
        "positive_source_sha256", "negative_source_sha256",
        "label_source", "label_reference",
    )
    missing = [key for key in required
               if not isinstance(row.get(key), str) or not row[key].strip()]
    if missing:
        raise ValueError(f"row {index}: missing required fields: {missing}")

    label_source = str(row["label_source"]).strip().lower()
    if label_source not in ALLOWED_LABEL_SOURCES:
        raise ValueError(
            f"row {index}: disallowed label_source={label_source!r}; "
            f"only verified sources allowed: {sorted(ALLOWED_LABEL_SOURCES)}"
        )

    split = str(row["split"]).strip().lower()
    if split not in {"train", "validation", "holdout"}:
        raise ValueError(f"row {index}: invalid split={split!r}")

    query = str(row["query"]).strip()
    positive = str(row["positive"]).strip()
    negative = str(row["negative"]).strip()
    for key in ("positive_source_sha256", "negative_source_sha256"):
        if not _SHA256_RE.fullmatch(str(row[key]).strip().lower()):
            raise ValueError(f"row {index}: {key} must be a 64-character SHA-256")
    if _text_sha256(positive) == _text_sha256(negative):
        raise ValueError(f"row {index}: positive and negative have identical normalized content")
    if "hard_negative" in row and type(row["hard_negative"]) is not bool:
        raise ValueError(f"row {index}: hard_negative must be a boolean")

    for key in ("query", "positive", "negative"):
        if len(str(row[key]).strip()) > _MAX_SPLIT_TEXT_CHARS:
            raise ValueError(f"row {index}: {key} exceeds bounded split scan length")

    return {
        "triplet_id": str(row["triplet_id"]).strip(),
        "split": split,
        "domain": str(row.get("domain", "mixed")).strip().lower() or "mixed",
        "language": str(row.get("language", "en")).strip().lower() or "en",
        "query": apply_nomic_prefix(query, query=True),
        "positive": apply_nomic_prefix(positive, query=False),
        "negative": apply_nomic_prefix(negative, query=False),
        "raw_query_sha256": _text_sha256(query),
        "positive_sha256": _text_sha256(positive),
        "negative_sha256": _text_sha256(negative),
        "group_id": str(row["group_id"]).strip(),
        "negative_group_id": str(row["negative_group_id"]).strip(),
        "query_group_id": str(row["query_group_id"]).strip(),
        "positive_source_sha256": str(row["positive_source_sha256"]).strip().lower(),
        "negative_source_sha256": str(row["negative_source_sha256"]).strip().lower(),
        "label_source": label_source,
        "label_reference": str(row["label_reference"]).strip(),
        "hard_negative": row.get("hard_negative", True),
    }


def validate_disjoint_partitions(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Validate rows and verify zero leakage between train/validation/holdout."""
    seen_ids: set[str] = set()
    by_split: dict[str, list[dict[str, Any]]] = {"train": [], "validation": [], "holdout": []}
    raw_texts: dict[str, list[str]] = {"train": [], "validation": [], "holdout": []}
    for idx, raw in enumerate(rows):
        parsed = validate_nomic_triplet_row(raw, index=idx)
        if parsed["triplet_id"] in seen_ids:
            raise ValueError(f"duplicate triplet_id: {parsed['triplet_id']}")
        seen_ids.add(parsed["triplet_id"])
        by_split[parsed["split"]].append(parsed)
        raw_texts[parsed["split"]].extend(
            str(raw[key]).strip() for key in ("query", "positive", "negative")
        )
    if any(not by_split[split] for split in ("train", "validation", "holdout")):
        raise ValueError("train, validation, and holdout splits must all be non-empty")

    # Check pairwise disjointness of groups, query groups, normalized queries, and doc hashes.
    splits = ("train", "validation", "holdout")
    sets = {}
    for split in splits:
        items = by_split[split]
        sets[split] = {
            "groups": {r["group_id"] for r in items} | {r["negative_group_id"] for r in items},
            "query_groups": {r["query_group_id"] for r in items},
            "queries": {r["raw_query_sha256"] for r in items},
            "sources": {r["positive_source_sha256"] for r in items} | {r["negative_source_sha256"] for r in items},
            "docs": {r["positive_sha256"] for r in items} | {r["negative_sha256"] for r in items},
        }
    for i, left in enumerate(splits):
        for right in splits[i + 1 :]:
            for key in ("groups", "query_groups", "queries", "sources", "docs"):
                overlap = sets[left][key] & sets[right][key]
                if overlap:
                    raise ValueError(
                        f"partition leakage detected between {left} and {right} on {key}: "
                        f"{len(overlap)} overlapping entries"
                    )

    comparison_count = sum(
        len(raw_texts[left]) * len(raw_texts[right])
        for index, left in enumerate(splits) for right in splits[index + 1:]
    )
    if comparison_count > _MAX_SPLIT_COMPARISONS:
        raise ValueError("Nomic split duplicate scan exceeds bounded comparison budget")
    if sum(len(text) for split in splits for text in raw_texts[split]) > _MAX_TOTAL_SPLIT_TEXT_CHARS:
        raise ValueError("Nomic split duplicate scan exceeds bounded total text budget")
    # Normalize each bounded immutable text once for repeated exact comparisons.
    text_rows = {
        split: [(_norm_text(text), _char_shingles(text)) for text in raw_texts[split]]
        for split in splits
    }
    for index, left in enumerate(splits):
        for right in splits[index + 1:]:
            for left_text, left_shingles in text_rows[left]:
                for right_text, right_shingles in text_rows[right]:
                    if left_text == right_text:
                        raise ValueError(f"partition leakage detected between {left} and {right} on exact text")
                    if left_shingles and right_shingles:
                        overlap = len(left_shingles & right_shingles) / len(left_shingles | right_shingles)
                        if overlap >= 0.80:
                            raise ValueError(f"partition leakage detected between {left} and {right} on near-duplicate text")

    domain_counts: dict[str, int] = {}
    for split in splits:
        for item in by_split[split]:
            d = item["domain"]
            domain_counts[d] = domain_counts.get(d, 0) + 1

    return {
        "valid": True,
        "counts": {split: len(by_split[split]) for split in splits},
        "domain_counts": domain_counts,
        "disjoint_checks_passed": True,
        "rows_by_split": by_split,
    }


def build_training_manifest(
    *,
    base_model: str = NOMIC_V2_MOE_MODEL,
    base_model_revision: str | None = None,
    deploy_dim: int = NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
    matryoshka_dims: Sequence[int] = DEFAULT_MATRYOSHKA_DIMS,
    temperature: float = 0.05,
    epochs: int = 2,
    batch_size: int = 16,
    learning_rate: float = 2e-5,
    seed: int = 17,
) -> dict[str, Any]:
    """Produce a reproducible training + per-hardware export specification manifest."""
    if not isinstance(base_model, str) or not is_nomic_v2_moe_model(base_model):
        raise ValueError("base_model must identify Nomic Embed Text v2 MoE")
    if base_model_revision is not None and (
            not isinstance(base_model_revision, str)
            or not _MODEL_REVISION_RE.fullmatch(base_model_revision)):
        raise ValueError("base_model_revision must be an exact 40-character lowercase commit SHA")
    validated_deploy = validate_nomic_embedding_dim(deploy_dim)
    validated_dims = tuple(sorted({validate_nomic_embedding_dim(int(d)) for d in matryoshka_dims}))
    if validated_deploy not in validated_dims:
        raise ValueError(f"deploy_dim={validated_deploy} must be included in matryoshka_dims={validated_dims}")
    if type(epochs) is not int or epochs < 1 or type(batch_size) is not int or batch_size < 1:
        raise ValueError("epochs and batch_size must be positive integers")
    if type(seed) is not int or seed < 0:
        raise ValueError("seed must be a non-negative integer")
    if (isinstance(temperature, bool) or not isinstance(temperature, (int, float))
            or not 0 < float(temperature) < float("inf")):
        raise ValueError("temperature must be finite and positive")
    if (isinstance(learning_rate, bool) or not isinstance(learning_rate, (int, float))
            or not 0 < float(learning_rate) < float("inf")):
        raise ValueError("learning_rate must be finite and positive")
    manifest = {
        "schema": "nomic_v2_moe_training_manifest.v1",
        "base_model": base_model,
        "base_model_revision": base_model_revision,
        "base_dimension": NOMIC_V2_MOE_BASE_DIMENSION,
        "deploy_dimension": validated_deploy,
        "matryoshka_dims": list(validated_dims),
        "supported_dims": list(NOMIC_V2_MOE_SUPPORTED_DIMS),
        "task_prefixes": {
            "query": "search_query: ",
            "document": "search_document: ",
        },
        "loss": {
            "type": "matryoshka_infonce_hard_negatives",
            "temperature": float(temperature),
            "l2_normalize_per_dim": True,
        },
        "hyperparameters": {
            "epochs": int(epochs),
            "batch_size": int(batch_size),
            "learning_rate": float(learning_rate),
            "seed": seed,
        },
        "label_policy": {
            "allowed_sources": sorted(ALLOWED_LABEL_SOURCES),
            "reject_runtime_pseudo_labels": True,
            "reject_unverified_labels": True,
        },
        "export_targets": [target.to_dict() for target in per_hardware_export_matrix(validated_deploy)],
    }
    return _seal_manifest(manifest)


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if stripped:
                rows.append(json.loads(stripped))
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Nomic v2 MoE Matryoshka 256d training plan & exports.")
    parser.add_argument("--dataset-jsonl", type=Path, default=None, help="Curated JSONL with verified triplets")
    parser.add_argument("--base-model-revision", default=None, help="Exact 40-character source model commit SHA")
    parser.add_argument("--deploy-dim", type=int, default=NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--dry-run", action="store_true", help="Validate schema, disjointness, and emit manifest without GPU allocation")
    parser.add_argument("--output-manifest", type=Path, default=None)
    args = parser.parse_args(argv)

    manifest = build_training_manifest(
        base_model_revision=args.base_model_revision,
        deploy_dim=args.deploy_dim,
        epochs=args.epochs,
        batch_size=args.batch_size,
        seed=args.seed,
    )
    if args.dataset_jsonl is not None:
        rows = _load_jsonl(args.dataset_jsonl)
        summary = validate_disjoint_partitions(rows)
        summary.pop("rows_by_split", None)
        manifest["dataset_validation"] = summary
        manifest["dataset_input"] = {
            "sha256": hashlib.sha256(args.dataset_jsonl.read_bytes()).hexdigest(),
            "row_count": len(rows),
        }
        manifest = _seal_manifest(manifest)

    if not args.dry_run:
        # Actual CUDA training requires explicit operator-assigned GPU slot and Dot's
        # finalized dataset; do not allocate CUDA silently here.
        print(
            "GPU training execution requires an operator-assigned GPU slot and finalized "
            "verified dataset; rerun with --dry-run to validate schema and export manifest.",
            file=sys.stderr,
        )
        return 2

    rendered = json.dumps(manifest, indent=2, ensure_ascii=False)
    if args.output_manifest is not None:
        _write_manifest_once(args.output_manifest, (rendered + "\n").encode("utf-8"))
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
