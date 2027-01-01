"""Export human-reviewed retrieval observations to a sealed Nomic triplet run."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Mapping
from pathlib import Path

from local_ai_hub.pipeline_manifest_validation import require_forward_available, validate_pipeline_manifest
from local_ai_hub.teacher_independent_review import _digest
from local_ai_hub.training_teacher import validate_teacher_proposal
from .train_nomic_v2_moe import (
    _seal_manifest, _write_manifest_once, build_training_manifest, validate_disjoint_partitions,
)

GROUP_ID_SCHEME = "project-id-sha256-v1"


def export_nomic_triplets(manifest: Mapping, *, synthetic_fixture: bool = False) -> list[dict]:
    if type(synthetic_fixture) is not bool:
        raise ValueError("synthetic_fixture must be explicit boolean")
    validate_pipeline_manifest(manifest, task_type="embedding")
    rows = []
    for example in manifest["examples"]:
        sample = example["sample"]
        provenance = sample.get("provenance", {})
        source = provenance.get("source") if isinstance(provenance, Mapping) else None
        expected_source = "synthetic-fixture" if synthetic_fixture else "authorized-local-rag"
        group = example["group_id"]
        if (source != expected_source or provenance.get("repository_sha256") != group
                or provenance.get("group_id_scheme") != GROUP_ID_SCHEME
                or len(group) != 64 or any(c not in "0123456789abcdef" for c in group)
                or sample.get("contract_version") != "nomic-retrieval-observation-v1"):
            raise ValueError("embedding export requires a repository-bound authorized source")
        events = example.get("events", [])
        teacher_candidates = [e for e in events if isinstance(e, Mapping) and e.get("stage") == "candidate"
                              and e.get("teacher_verified") is True]
        direct_candidates = [e for e in events if isinstance(e, Mapping) and e.get("stage") == "candidate"
                             and e.get("source") == "human_reviewed_retrieval"
                             and e.get("label_source") == "human_reviewed"]
        approvals = [e for e in events if isinstance(e, Mapping) and e.get("stage") == "approved"]
        if not approvals or (not teacher_candidates and not direct_candidates):
            raise ValueError("embedding example lacks verified human approval")
        direct_human = not teacher_candidates and bool(direct_candidates)
        # Direct human judgments bind each source hash independently below.
        # Teacher-derived labels require a pinned retrieval index revision.
        index_digest = provenance.get("index_revision_sha256")
        if not synthetic_fixture and not direct_human and (
                type(index_digest) is not str or len(index_digest) != 64
                or any(c not in "0123456789abcdef" for c in index_digest)):
            raise ValueError("embedding export requires a pinned index revision")
        candidate = direct_candidates[-1] if direct_human else teacher_candidates[-1]
        approval = approvals[-1]
        if not all(isinstance(approval.get(k), str) and approval[k].strip() for k in ("reviewer", "reason", "label")):
            raise ValueError("embedding example lacks explicit human review")
        try:
            label = json.loads(approval["label"])
        except ValueError as exc:
            raise ValueError("approved embedding label must be JSON") from exc
        inputs = sample.get("input")
        if not isinstance(inputs, Mapping):
            raise ValueError("embedding input is not an object")
        if direct_human:
            quality = sample.get("quality")
            positive_ids = label.get("positive_ids") if isinstance(label, Mapping) else None
            negative_ids = label.get("negative_ids") if isinstance(label, Mapping) else None
            candidate_ids = inputs.get("candidate_ids")
            candidate_texts = inputs.get("candidate_texts")
            source_hashes = provenance.get("source_sha256")
            if (approval.get("label_source") != "human_reviewed"
                    or approval.get("human_approved") is not True
                    or approval.get("decision") != "human_approved"
                    or not isinstance(candidate.get("judgment_id"), str)
                    or not candidate["judgment_id"].strip()
                    or approval.get("judgment_id") != candidate.get("judgment_id")
                    or provenance.get("judgment_id") != candidate.get("judgment_id")
                    or not isinstance(quality, Mapping) or quality.get("label_source") != "human_reviewed"
                    or not isinstance(label, Mapping) or set(label) != {"positive_ids", "negative_ids"}
                    or not isinstance(inputs.get("query"), str) or not inputs["query"].strip()
                    or not isinstance(candidate_ids, list) or not 2 <= len(candidate_ids) <= 16
                    or any(not isinstance(identity, str) or len(identity) != 64
                           or set(identity) - set("0123456789abcdef") for identity in candidate_ids)
                    or len(set(candidate_ids)) != len(candidate_ids)
                    or not isinstance(candidate_texts, list) or len(candidate_texts) != len(candidate_ids)
                    or any(not isinstance(text, str) or not text.strip() or len(text) > 16_384 for text in candidate_texts)
                    or not isinstance(source_hashes, Mapping) or set(source_hashes) != set(candidate_ids)
                    or any(not isinstance(value, str) or len(value) != 64
                           or set(value) - set("0123456789abcdef") for value in source_hashes.values())
                    or not isinstance(positive_ids, list) or not positive_ids
                    or not isinstance(negative_ids, list) or not negative_ids
                    or any(not isinstance(identity, str) or identity not in candidate_ids
                           for identity in positive_ids + negative_ids)
                    or len(set(positive_ids)) != len(positive_ids)
                    or len(set(negative_ids)) != len(negative_ids)
                    or set(positive_ids) & set(negative_ids)):
                raise ValueError("invalid direct human-reviewed embedding labels")
            bound = inputs
        else:
            chosen = approval.get("approved_proposal")
            if not isinstance(chosen, Mapping):
                raise ValueError("approved embedding proposal lacks review receipt")
            if chosen is not None:
                receipt = approval.get("review_receipt")
                if not isinstance(receipt, Mapping):
                    raise ValueError("approved embedding proposal lacks review receipt")
                hashes = receipt.get("proposal_sha256")
                decision = approval.get("decision")
                if (approval.get("human_approved") is not True or decision not in ("primary", "secondary")
                        or not isinstance(hashes, list) or len(hashes) != 2 or not isinstance(chosen, Mapping)
                        or receipt.get("status") not in ("agreement", "disagreement")
                        or _digest(dict(chosen)) != hashes[0 if decision == "primary" else 1]):
                    raise ValueError("approved embedding proposal is not bound to review")
                proposal = dict(chosen)
            else:
                proposal = {"schema_version": candidate.get("proposal_schema_version"),
                            "example_id": example["record_id"], "task": candidate.get("task"),
                            **{k: candidate.get(k) for k in ("input", "raw_output", "ideal_output", "label",
                                                             "reason", "confidence", "teacher", "evidence")}}
            if (proposal.get("example_id") != example["record_id"] or proposal.get("task") != "embedding"
                    or proposal.get("label") != label or not validate_teacher_proposal(proposal).verified):
                raise ValueError("invalid approved embedding proposal")
            bound = proposal["input"]
        if (any(bound.get(k) != inputs.get(k) for k in ("query", "candidate_ids", "candidate_texts"))
                or bound.get("contract_version") != sample.get("contract_version")):
            raise ValueError("approved embedding input differs from capture")
        ids, texts = bound["candidate_ids"], bound["candidate_texts"]
        if (len(ids) > 16 or (not synthetic_fixture and any(
                len(identity) != 64 or any(c not in "0123456789abcdef" for c in identity)
                for identity in ids))):
            raise ValueError("embedding candidate identity or count violates capture contract")
        documents = dict(zip(ids, texts))
        positions = {identity: index for index, identity in enumerate(ids)}
        observed_rank = provenance.get("candidate_order") == "retrieval_observed_not_judged"
        reference = _digest(dict(approval))
        split = {"train": "train", "dev": "validation", "test": "holdout"}[example["split"]]
        for positive in label["positive_ids"]:
            for negative in label["negative_ids"]:
                pos, neg = documents[positive], documents[negative]
                rows.append({
                    "triplet_id": _digest([example["record_id"], positive, negative, reference]),
                    "split": split, "query": bound["query"], "positive": pos, "negative": neg,
                    "group_id": group, "negative_group_id": group, "query_group_id": group,
                    "positive_source_sha256": hashlib.sha256(pos.encode()).hexdigest(),
                    "negative_source_sha256": hashlib.sha256(neg.encode()).hexdigest(),
                    "label_source": "synthetic_verified" if synthetic_fixture else "human_reviewed",
                    # A human-reviewed negative ranked ahead of the positive
                    # is hard for the observed retriever. Rank never supplies
                    # the relevance label itself.
                    "label_reference": reference,
                    "hard_negative": observed_rank and positions[negative] < positions[positive],
                    "hard_negative_basis": "observed_retrieval_rank" if observed_rank else "unassessed",
                })
    validate_disjoint_partitions(rows)
    return rows


def validate_nomic_training_approval(run: Mapping, approved_path: str | Path | None) -> Path:
    """Reconstruct reviewed triplets from the pinned source before real training."""
    if run.get("data_class") != "operator-reviewed-local" or approved_path is None:
        raise ValueError("real Nomic training requires an approved source manifest")
    path = Path(approved_path).resolve(strict=True)
    approved = json.loads(path.read_text(encoding="utf-8"))
    validate_pipeline_manifest(approved, task_type="embedding")
    require_forward_available(approved)
    if run.get("approved_pipeline_sha256") != approved["sha256"]:
        raise ValueError("Nomic approved pipeline identity mismatch")
    rows = export_nomic_triplets(approved)
    data = b"".join(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False).encode() + b"\n" for row in rows)
    expected = run.get("dataset_input")
    if (not isinstance(expected, Mapping) or expected.get("row_count") != len(rows)
            or expected.get("sha256") != hashlib.sha256(data).hexdigest()):
        raise ValueError("Nomic dataset differs from approved source manifest")
    return path


def write_nomic_run(manifest: Mapping, output: Path, *, base_model_revision: str,
                    synthetic_fixture: bool = False) -> dict:
    rows = export_nomic_triplets(manifest, synthetic_fixture=synthetic_fixture)
    if not synthetic_fixture:
        require_forward_available(manifest)
    data = b"".join(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False).encode() + b"\n" for row in rows)
    validation = validate_disjoint_partitions(rows)
    validation.pop("rows_by_split")
    run = build_training_manifest(base_model_revision=base_model_revision)
    if not base_model_revision:
        raise ValueError("exact base model revision required")
    run["dataset_input"] = {"sha256": hashlib.sha256(data).hexdigest(), "row_count": len(rows)}
    run["dataset_validation"] = validation
    run["approved_pipeline_sha256"] = manifest["sha256"]
    run["data_class"] = "synthetic-fixture" if synthetic_fixture else "operator-reviewed-local"
    run = _seal_manifest(run)
    dataset_hash = _write_manifest_once(output / "triplets.jsonl", data)
    run_hash = _write_manifest_once(output / "run-manifest.json",
                                    (json.dumps(run, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode())
    return {"dataset_sha256": dataset_hash, "run_manifest_sha256": run_hash, "rows": len(rows)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approved-manifest", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--base-model-revision", required=True)
    parser.add_argument("--synthetic-fixture", action="store_true")
    args = parser.parse_args(argv)
    try:
        manifest = json.loads(args.approved_manifest.read_text(encoding="utf-8"))
        receipt = write_nomic_run(manifest, args.output_dir, base_model_revision=args.base_model_revision,
                                  synthetic_fixture=args.synthetic_fixture)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(2, f"Export failed: {type(exc).__name__}\n")
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
