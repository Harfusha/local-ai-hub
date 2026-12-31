from __future__ import annotations

import hashlib
import json

import pytest

from tools.model_training.retrieval_split_export import (
    build_grouped_splits,
    export_reviewed_splits,
    load_frozen_reviewed_export,
)


def _row(project: str, index: int) -> dict:
    positive = f"positive document {project} {index}"
    negative = f"negative document {project} {index}"
    return {
        "triplet_id": f"{project}-{index}",
        "split": "train",
        "query": f"query about {project} {index}",
        "positive": positive,
        "negative": negative,
        "project_id": project,
        "group_id": project,
        "negative_group_id": project,
        "query_group_id": f"query-family-{project}-{index}",
        "positive_source_sha256": hashlib.sha256(positive.encode()).hexdigest(),
        "negative_source_sha256": hashlib.sha256(negative.encode()).hexdigest(),
        "label_source": "human_reviewed",
        "label_reference": f"review-receipt-{project}-{index}",
    }


def _exports():
    exports = []
    for project in ("repo-a", "repo-b", "repo-c", "repo-d"):
        row = _row(project, 0)
        payload = (json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
        exports.append(({
            "schema": "retrieval-reviewed-train-v1",
            "label_source": "human_reviewed",
            "independent_evaluation_required": True,
            "content_sha256": hashlib.sha256(payload).hexdigest(),
            "rows": 1,
        }, [row]))
    return exports


def test_reviewed_exports_get_deterministic_project_grouped_splits():
    rows, manifest = build_grouped_splits(_exports(), seed=17)
    again, second_manifest = build_grouped_splits(_exports(), seed=17)

    assert rows == again
    assert manifest["project_counts"] == second_manifest["project_counts"]
    assert manifest["project_counts"] == {"train": 2, "validation": 1, "holdout": 1}
    assert all(row["label_source"] == "human_reviewed" for row in rows)


def test_requires_three_projects_and_preserves_source_labels():
    with pytest.raises(ValueError, match="three independent repository groups"):
        build_grouped_splits(_exports()[:2])

    exports = _exports()
    exports[0][1][0]["label_source"] = "model_ranked"
    with pytest.raises(ValueError, match="human judgment reference"):
        build_grouped_splits(exports)


def test_rejects_cross_project_source_overlap_instead_of_reassigning_labels():
    exports = _exports()
    exports[1][1][0]["positive_source_sha256"] = exports[0][1][0]["positive_source_sha256"]
    with pytest.raises(ValueError, match="leakage"):
        build_grouped_splits(exports)


def test_frozen_export_loader_verifies_bytes_and_row_count(tmp_path):
    data = json.dumps(_row("repo-a", 0), sort_keys=True, separators=(",", ":")).encode() + b"\n"
    export = tmp_path / "retrieval-reviewed-test.jsonl"
    manifest_path = tmp_path / "retrieval-reviewed-test.manifest.json"
    export.write_bytes(data)
    manifest_path.write_text(json.dumps({
        "schema": "retrieval-reviewed-train-v1",
        "label_source": "human_reviewed",
        "independent_evaluation_required": True,
        "content_sha256": hashlib.sha256(data).hexdigest(),
        "rows": 1,
    }), encoding="utf-8")

    manifest, rows = load_frozen_reviewed_export(manifest_path)
    assert manifest["rows"] == len(rows) == 1

    export.write_bytes(data + data)
    with pytest.raises(ValueError, match="checksum mismatch"):
        load_frozen_reviewed_export(manifest_path)


def test_end_to_end_export_writes_bound_dataset_and_refuses_replacement(tmp_path):
    manifests = []
    for manifest, rows in _exports()[:3]:
        row = rows[0]
        data = (json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
        export = tmp_path / f"retrieval-reviewed-{row['project_id']}.jsonl"
        export.write_bytes(data)
        source_manifest = tmp_path / f"retrieval-reviewed-{row['project_id']}.manifest.json"
        source_manifest.write_text(json.dumps(manifest), encoding="utf-8")
        manifests.append(source_manifest)

    output = tmp_path / "approved-nomic.jsonl"
    result = export_reviewed_splits(manifests, output, seed=3)
    assert result["row_counts"] == {"train": 1, "validation": 1, "holdout": 1}
    assert hashlib.sha256(output.read_bytes()).hexdigest() == result["dataset_sha256"]
    assert export_reviewed_splits(manifests, output, seed=3) == result
    output.write_bytes(b"operator data must not be overwritten")
    with pytest.raises(FileExistsError, match="existing training artifact"):
        export_reviewed_splits(manifests, output, seed=3)
