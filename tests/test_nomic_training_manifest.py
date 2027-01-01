from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tools.model_training.train_nomic_v2_moe import (
    _canonical,
    build_training_manifest,
    main,
    validate_disjoint_partitions,
    validate_nomic_triplet_row,
)


def _row(index: int, split: str, query: str, positive: str, negative: str) -> dict:
    return {
        "triplet_id": f"triplet-{index}",
        "split": split,
        "query": query,
        "positive": positive,
        "negative": negative,
        "group_id": f"positive-group-{index}",
        "negative_group_id": f"negative-group-{index}",
        "query_group_id": f"query-group-{index}",
        "positive_source_sha256": f"{index + 1:064x}",
        "negative_source_sha256": f"{index + 101:064x}",
        "label_source": "human_reviewed",
        "label_reference": f"review-{index}",
    }


def _rows() -> list[dict]:
    return [
        _row(1, "train", "parse config values", "parse the config file", "run a cache query"),
        _row(2, "validation", "restore account access", "restore the account", "paint a garden fence"),
        _row(3, "holdout", "inspect database locks", "inspect active lock rows", "sort old photographs"),
    ]


def test_nomic_triplet_validator_rejects_non_string_fields_and_bad_hashes():
    row = _row(1, "train", "parse config", "read config", "start process")
    row["query"] = None
    with pytest.raises(ValueError, match="missing required fields"):
        validate_nomic_triplet_row(row)
    row = _row(1, "train", "parse config", "read config", "start process")
    row["positive_source_sha256"] = "not-a-sha256"
    with pytest.raises(ValueError, match="64-character SHA-256"):
        validate_nomic_triplet_row(row)
    row = _row(1, "train", "parse config", "read config", "start process")
    row["hard_negative"] = "false"
    with pytest.raises(ValueError, match="hard_negative must be a boolean"):
        validate_nomic_triplet_row(row)


def test_nomic_splits_require_holdout_and_reject_near_duplicate_text():
    rows = _rows()
    with pytest.raises(ValueError, match="all be non-empty"):
        validate_disjoint_partitions(rows[:2])
    rows[2]["query"] = rows[0]["query"] + "!"
    with pytest.raises(ValueError, match="near-duplicate text"):
        validate_disjoint_partitions(rows)


def test_nomic_dry_run_fingerprints_exact_input_and_manifest(tmp_path: Path):
    rows = _rows()
    data_path = tmp_path / "approved-triplets.jsonl"
    data_path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    output_path = tmp_path / "nomic-manifest.json"
    assert main([
        "--dataset-jsonl", str(data_path), "--output-manifest", str(output_path), "--dry-run",
    ]) == 0
    manifest = json.loads(output_path.read_text(encoding="utf-8"))
    expected_dataset_sha = hashlib.sha256(data_path.read_bytes()).hexdigest()
    assert manifest["dataset_input"] == {"sha256": expected_dataset_sha, "row_count": 3}
    assert manifest["manifest_sha256"] == hashlib.sha256(
        _canonical({key: value for key, value in manifest.items() if key != "manifest_sha256"})
    ).hexdigest()
    assert manifest["hyperparameters"]["seed"] == 17
    assert manifest["dataset_validation"]["counts"] == {"train": 1, "validation": 1, "holdout": 1}
    original_bytes = output_path.read_bytes()
    assert main([
        "--dataset-jsonl", str(data_path), "--output-manifest", str(output_path), "--dry-run",
    ]) == 0
    assert output_path.read_bytes() == original_bytes
    with pytest.raises(FileExistsError, match="existing manifest differs"):
        main([
            "--dataset-jsonl", str(data_path), "--output-manifest", str(output_path), "--dry-run",
            "--base-model-revision", "a" * 40,
        ])
    assert output_path.read_bytes() == original_bytes


def test_nomic_recipe_fingerprint_is_stable_and_seeded():
    first = build_training_manifest(seed=23)
    second = build_training_manifest(seed=23)
    assert first == second
    changed = build_training_manifest(seed=24)
    assert first["manifest_sha256"] != changed["manifest_sha256"]


def test_nomic_recipe_rejects_other_model_families_and_invalid_parameters():
    with pytest.raises(ValueError, match="Nomic Embed Text v2 MoE"):
        build_training_manifest(base_model="some-other-embedding-model")
    with pytest.raises(ValueError, match="positive integers"):
        build_training_manifest(epochs=0)
    with pytest.raises(ValueError, match="temperature"):
        build_training_manifest(temperature=float("nan"))


def test_nomic_split_normalizes_each_text_once_for_pairwise_comparisons(monkeypatch):
    from tools.model_training import train_nomic_v2_moe as trainer

    original = trainer._norm_text
    calls = []

    def track(text):
        calls.append(text)
        return original(text)

    rows = _rows()
    monkeypatch.setattr(trainer, "_norm_text", track)
    result = validate_disjoint_partitions(rows)
    assert result["counts"] == {"train": 1, "validation": 1, "holdout": 1}
    # Triplet hashes, exact comparison keys, and shingle preparation remain.
    # No extra normalization may occur per cross-partition comparison.
    assert len(calls) <= 11 * len(rows)

    rows[2]["negative"] = rows[0]["query"].upper()
    with pytest.raises(ValueError, match="exact text"):
        validate_disjoint_partitions(rows)
