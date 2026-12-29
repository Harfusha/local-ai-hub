from local_ai_hub.evidence_merge import merge_overlapping_evidence


def test_merge_does_not_attribute_text_beyond_recorded_range():
    records = [
        {"path": "src/example.py", "start_line": 1, "end_line": 1, "text": "first\nforged", "score": 1},
        {"path": "src/example.py", "start_line": 2, "end_line": 2, "text": "second"},
    ]
    merged, = merge_overlapping_evidence(records)
    assert merged["text"] == "first\nsecond"



def test_merged_evidence_does_not_inherit_unverified_recovery_metadata():
    first = {
        "path": "src/example.py",
        "start_line": 1,
        "end_line": 1,
        "text": "first",
        "score": 2,
        "content_hash": "old-hash",
        "read_at": 123.0,
        "slice_recovery": {"path": "src/example.py", "content_hash": "old-hash"},
        "fallback_reason": "old-failure",
        "truncation_reason": "old-truncation",
    }
    second = {
        "path": "src/example.py",
        "start_line": 2,
        "end_line": 2,
        "text": "second",
        "content_hash": "old-hash",
    }

    merged, = merge_overlapping_evidence([first, second])

    assert merged["text"] == "first\nsecond"
    assert merged["snapshot_verified"] is False
    assert merged["partial"] is False
    for field in ("read_at", "slice_recovery", "fallback_reason", "truncation_reason"):
        assert field not in merged
