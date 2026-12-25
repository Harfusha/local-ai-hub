import hashlib

import pytest
from tools.model_training.revalidate_structural_corpus import (
    explicit_structural_judgments, _verified_blob_document,
)


def fixture():
    source = b"def target():\n    return 1\n"
    common = {"group_id": "synthetic", "source_commit": "a" * 40, "source_path": "sample.py",
              "source_sha256": hashlib.sha256(source).hexdigest(), "line_start": 1, "line_end": 2,
              "node_kind": "function", "literal": None, "imported": None, "module": None}
    docs = {"p": {**common, "symbol": "target", "text": "sample.py\ndef target():\n    return 1"},
            "n1": {**common, "source_path": "other.py", "symbol": "first", "text": "other.py\ndef first():\n    return 2"},
            "n2": {**common, "source_path": "another.py", "symbol": "second", "text": "another.py\ndef second():\n    return 3"}}
    case = {"language": "en", "group_id": "synthetic", "text": "Where is `target` defined in `sample.py`?",
            "relevant_document_ids": ["p"], "candidate_document_ids": ["n2", "p", "n1"],
            "label_evidence": {**{k: common[k] for k in ("source_commit", "source_path", "source_sha256", "line_start", "line_end")},
                               "kind": "definition", "anchor": "target"}}
    return case, docs, source


def test_frozen_exact_anchor_negative_order_and_source_hash():
    case, docs, source = fixture()
    _verified_blob_document(docs["p"], source)
    assert explicit_structural_judgments(case, docs) == ["n2", "n1"]
    assert "judged_negative_document_ids" not in case


@pytest.mark.parametrize("defect", ["semantic", "candidate_contains_anchor", "source_origin", "node_kind", "explicit_unknown", "existing_judgment", "duplicate"])
def test_unknown_or_nonstructural_case_never_promoted_to_full_qrels(defect):
    case, docs, _ = fixture()
    if defect == "semantic": case["text"] = "What function manages the desired behavior?"
    elif defect == "candidate_contains_anchor": docs["n1"]["text"] += "\ntarget()"
    elif defect == "source_origin": docs["n1"]["group_id"] = "other-project"
    elif defect == "node_kind": docs["p"]["node_kind"] = "import"
    elif defect == "explicit_unknown": case["unjudged_document_ids"] = ["n1"]
    elif defect == "existing_judgment": case["judged_negative_document_ids"] = ["n1"]
    else: case["candidate_document_ids"].append("n1")
    with pytest.raises(ValueError):
        explicit_structural_judgments(case, docs)


def test_pinned_source_hash_and_span_must_match():
    _, docs, source = fixture()
    with pytest.raises(ValueError, match="hash"):
        _verified_blob_document(docs["p"], source + b"# changed\n")
    docs["p"]["text"] = "sample.py\ndef target():\n    return 4"
    with pytest.raises(ValueError, match="span"):
        _verified_blob_document(docs["p"], source)
