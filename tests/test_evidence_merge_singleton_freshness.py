import hashlib

import pytest

from local_ai_hub.evidence_merge import merge_overlapping_evidence


@pytest.mark.parametrize("remove", [False, True])
def test_singleton_evidence_cannot_claim_current_snapshot_after_source_changes(tmp_path, remove):
    source = tmp_path / "sample.py"
    source.write_bytes(b"old source\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    record = {
        "path": "sample.py", "start_line": 1, "end_line": 1, "text": "old source",
        "content_hash": digest, "snapshot_verified": True, "freshness": "verified",
        "revision_verified": True, "partial": True,
        "slice_recovery": {"path": "sample.py", "start_line": 2, "end_line": 3, "content_hash": digest},
    }
    if remove:
        source.unlink()
    else:
        source.write_bytes(b"new source\n")
    merged, = merge_overlapping_evidence([record], root=tmp_path)
    assert merged.get("snapshot_verified") is not True
    assert merged.get("revision_verified") is not True
    assert merged.get("freshness") != "verified"
    assert not merged.get("slice_recovery")


@pytest.mark.parametrize(
    ("text", "end_line", "reason"),
    [("invented", 1, "source_text_mismatch"), ("actual", 2, "source_range_invalid")],
)
def test_singleton_hash_alone_cannot_verify_text_or_bounds(tmp_path, text, end_line, reason):
    source = tmp_path / "sample.py"
    source.write_bytes(b"actual\n")
    record = {
        "path": "sample.py", "start_line": 1, "end_line": end_line, "text": text,
        "content_hash": hashlib.sha256(source.read_bytes()).hexdigest(),
        "snapshot_verified": True, "revision_verified": True, "freshness": "verified",
    }
    merged, = merge_overlapping_evidence([record], root=tmp_path)
    assert merged["snapshot_verified"] is False
    assert merged["revision_verified"] is False
    assert merged["fallback_reason"] == reason
    assert merged["freshness"] != "verified"
