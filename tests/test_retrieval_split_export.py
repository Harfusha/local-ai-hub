from __future__ import annotations

import hashlib
import json
import uuid

import pytest

from tools.model_training.retrieval_split_export import (
    build_grouped_splits,
    export_reviewed_splits,
    load_frozen_reviewed_export,
)


GROUP_ID_SCHEME = "project-id-sha256-v1"
_GROUP_DOMAIN = b"local-ai-hub:retrieval-project-group:v1\0"


def _group_id(family: str) -> str:
    project_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"synthetic:{family}"))
    return hashlib.sha256(_GROUP_DOMAIN + project_id.encode("ascii")).hexdigest()


def _row(project: str, index: int, *, family: str | None = None) -> dict:
    positive = f"positive document {project} {index}"
    negative = f"negative document {project} {index}"
    group_id = _group_id(family or project)
    return {
        "triplet_id": f"{project}-{index}",
        "split": "train",
        "query": f"query about {project} {index}",
        "positive": positive,
        "negative": negative,
        "project_id": group_id,
        "group_id": group_id,
        "negative_group_id": group_id,
        "group_id_scheme": GROUP_ID_SCHEME,
        "query_group_id": f"query-family-{project}-{index}",
        "positive_source_sha256": hashlib.sha256(positive.encode()).hexdigest(),
        "negative_source_sha256": hashlib.sha256(negative.encode()).hexdigest(),
        "label_source": "human_reviewed",
        "label_reference": f"review-receipt-{project}-{index}",
    }


def _export(project: str, *, family: str | None = None):
    row = _row(project, 0, family=family)
    payload = (json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
    return ({
        "schema": "retrieval-reviewed-train-v2",
        "group_id_scheme": GROUP_ID_SCHEME,
        "label_source": "human_reviewed",
        "independent_evaluation_required": True,
        "content_sha256": hashlib.sha256(payload).hexdigest(),
        "rows": 1,
    }, [row])


def _exports():
    return [_export(project) for project in ("repo-a", "repo-b", "repo-c", "repo-d")]


def test_reviewed_exports_get_deterministic_project_grouped_splits():
    rows, manifest = build_grouped_splits(_exports(), seed=17)
    again, second_manifest = build_grouped_splits(_exports(), seed=17)

    assert rows == again
    assert manifest["project_counts"] == second_manifest["project_counts"]
    assert manifest["project_counts"] == {"train": 2, "validation": 1, "holdout": 1}
    assert all(row["label_source"] == "human_reviewed" for row in rows)


def test_clones_share_group_and_split_without_inflating_independent_count():
    exports = [
        _export("clone-a", family="repo-family-a"),
        _export("clone-b", family="repo-family-a"),
        _export("repo-c"),
        _export("repo-d"),
    ]
    rows, manifest = build_grouped_splits(exports, seed=17)
    assigned = {row["triplet_id"]: row["split"] for row in rows}
    assert assigned["clone-a-0"] == assigned["clone-b-0"]
    assert sum(manifest["project_counts"].values()) == 3


def test_clones_do_not_satisfy_three_independent_group_minimum():
    exports = [
        _export("clone-a", family="repo-family-a"),
        _export("clone-b", family="repo-family-a"),
        _export("repo-c"),
    ]
    with pytest.raises(ValueError, match="three independent repository groups"):
        build_grouped_splits(exports)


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


def test_rejects_legacy_path_group_exports_as_independent_sources():
    exports = _exports()
    exports[0][0]["schema"] = "retrieval-reviewed-train-v1"
    with pytest.raises(ValueError, match="frozen human-reviewed"):
        build_grouped_splits(exports)


def test_rejects_checkout_local_train_only_group_as_independent():
    exports = _exports()
    exports[0][0]["group_id_scheme"] = "checkout-path-train-only-v1"
    exports[0][1][0]["group_id_scheme"] = "checkout-path-train-only-v1"
    with pytest.raises(ValueError, match="only frozen human-reviewed"):
        build_grouped_splits(exports)


def test_frozen_export_loader_verifies_bytes_and_row_count(tmp_path):
    data = json.dumps(_row("repo-a", 0), sort_keys=True, separators=(",", ":")).encode() + b"\n"
    export = tmp_path / "retrieval-reviewed-test.jsonl"
    manifest_path = tmp_path / "retrieval-reviewed-test.manifest.json"
    export.write_bytes(data)
    manifest_path.write_text(json.dumps({
        "schema": "retrieval-reviewed-train-v2",
        "group_id_scheme": GROUP_ID_SCHEME,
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
