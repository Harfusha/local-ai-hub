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
