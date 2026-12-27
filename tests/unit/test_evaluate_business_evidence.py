import hashlib

import pytest

from tools.evaluate_business_evidence import evaluate


@pytest.fixture
def labeled_source(tmp_path):
    source = tmp_path / "policy.py"
    source.write_text(
        "def check(x):\n"
        "    assert x > 0\n"
        "    assert x < 10\n"
        "    assert x != 5\n"
        "    return x\n",
        encoding="utf-8",
    )
    entry = {
        "path": source.name,
        "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "positive": [[2, 2], [5, 5]],
        "negative": [[3, 3]],
        "complete": False,
    }
    return tmp_path, {"schema": "business_evidence_labels.v1", "files": [entry]}


def test_identical_guards_at_distinct_locations_keep_both_citations(tmp_path):
    source = tmp_path / "policy.py"
    source.write_text("def check(x):\n    assert x > 0\n    x -= 1\n    assert x > 0\n", encoding="utf-8")
    manifest = {"schema": "business_evidence_labels.v1", "files": [{
        "path": source.name, "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "positive": [[2, 2], [4, 4]], "negative": [], "complete": True,
    }]}
    result = evaluate(tmp_path, manifest)
    assert result["true_positive"] == 2 and result["false_negative"] == 0


def test_partial_labels_keep_unknown_separate(labeled_source):
    root, manifest = labeled_source
    result = evaluate(root, manifest)
    assert (result["true_positive"], result["false_positive"], result["false_negative"]) == (1, 1, 1)
    assert result["unadjudicated"] == 1
    assert result["precision_adjudicated"] == result["recall_observed"] == 0.5
    assert not result["complete"]


def test_complete_labels_adjudicate_remaining_observations(labeled_source):
    root, manifest = labeled_source
    manifest["files"][0]["complete"] = True
    result = evaluate(root, manifest)
    assert result["false_positive"] == 2
    assert result["unadjudicated"] == 0
    assert result["complete"]


def test_unavailable_file_suppresses_whole_manifest_metrics(labeled_source):
    root, manifest = labeled_source
    source = root / "unknown.xyz"
    source.write_text("rule\n", encoding="utf-8")
    manifest["files"].append({
        "path": source.name, "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "positive": [[1, 1]], "negative": [], "complete": True,
    })
    result = evaluate(root, manifest)
    assert result["evaluated_file_count"] == 1
    assert result["precision_adjudicated"] is None and result["recall_observed"] is None
    assert result["evaluated_file_metrics"]["recall_observed"] == 0.5
    assert not result["complete"]


def test_unsupported_source_is_unavailable_even_with_complete_labels(tmp_path):
    source = tmp_path / "policy.xyz"
    source.write_text("rule\n", encoding="utf-8")
    manifest = {"schema": "business_evidence_labels.v1", "files": [{
        "path": source.name, "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "positive": [[1, 1]], "negative": [], "complete": True,
    }]}
    result = evaluate(tmp_path, manifest)
    assert not result["complete"]
    assert result["unavailable_files"] == [{"path": "policy.xyz", "error_class": "UnsupportedSourceType"}]


def test_labels_are_bound_to_source_and_cannot_conflict(labeled_source):
    root, manifest = labeled_source
    entry = manifest["files"][0]
    entry["negative"].append([2, 2])
    with pytest.raises(ValueError, match="contradictory"):
        evaluate(root, manifest)
    entry["negative"].pop()
    entry["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="digest"):
        evaluate(root, manifest)
