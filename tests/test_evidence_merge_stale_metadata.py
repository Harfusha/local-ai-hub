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


def _metadata_only_rag_records():
    import hashlib

    source = b"line one\nline two\nline three\nline four\n"
    digest = hashlib.sha256(source).hexdigest()
    return source, [
        {"path": "sample.py", "chunk_no": 0, "start_line": 1, "end_line": 2,
         "content_hash": digest, "revision": "fixture-r1", "semantic": True,
         "evidence_id": "E00000000000000000001"},
        {"path": "sample.py", "chunk_no": 1, "start_line": 3, "end_line": 4,
         "content_hash": digest, "revision": "fixture-r1", "semantic": True,
         "evidence_id": "E00000000000000000002"},
    ]


def test_metadata_only_rag_rows_keep_individual_ids_without_source_snapshot(monkeypatch, tmp_path):
    import copy
    from pathlib import Path

    _, records = _metadata_only_rag_records()
    before = copy.deepcopy(records)
    monkeypatch.setattr(Path, "is_file", lambda _path: False)
    merged = merge_overlapping_evidence(records, root=tmp_path)
    assert len(merged) == 2
    assert [item["evidence_id"] for item in merged] == [item["evidence_id"] for item in records]
    assert [item["chunk_no"] for item in merged] == [0, 1]
    for item, original in zip(merged, records, strict=True):
        assert all(item[key] == value for key, value in original.items())
        assert "text" not in item and "content" not in item
        assert item["snapshot_verified"] is False
        assert item["revision_verified"] is False
        assert item["freshness"] == "unverified"
        assert item["merge_skipped_reason"] == "metadata_only_source_unverified"
        assert "merged_from_count" not in item
    assert records == before


def test_metadata_only_stale_snapshot_keeps_original_receipts_and_no_recovery(monkeypatch, tmp_path):
    from pathlib import Path
    import local_ai_hub.evidence_merge as module

    _, records = _metadata_only_rag_records()
    records[0].update(snapshot_verified=True, revision_verified=True,
                      freshness="verified", read_at=1.0, slice_recovery={"old": True})
    monkeypatch.setattr(Path, "is_file", lambda _path: True)
    monkeypatch.setattr(module, "_read_verified_source", lambda *_args: b"changed snapshot")
    merged = merge_overlapping_evidence(records, root=tmp_path)
    assert [item["evidence_id"] for item in merged] == [item["evidence_id"] for item in records]
    for item in merged:
        assert item["freshness"] == "stale"
        assert item["fallback_reason"] == "disk_hash_mismatch"
        assert item["snapshot_verified"] is item["revision_verified"] is False
        assert "text" not in item and "slice_recovery" not in item and "read_at" not in item


def test_metadata_only_merge_does_not_discard_literal_text_sibling(monkeypatch, tmp_path):
    from pathlib import Path

    _, records = _metadata_only_rag_records()
    records[1]["text"] = "line three\nline four"
    monkeypatch.setattr(Path, "is_file", lambda _path: False)
    merged = merge_overlapping_evidence(records, root=tmp_path)
    assert [item["evidence_id"] for item in merged] == [item["evidence_id"] for item in records]
    assert "text" not in merged[0]
    assert merged[1]["text"] == records[1]["text"]
    assert merged[1]["start_line"] == 3 and merged[1]["end_line"] == 4


def test_metadata_only_matching_snapshot_can_still_merge_exact_text(monkeypatch, tmp_path):
    from pathlib import Path
    import local_ai_hub.evidence_merge as module

    source, records = _metadata_only_rag_records()
    monkeypatch.setattr(Path, "is_file", lambda _path: True)
    monkeypatch.setattr(module, "_read_verified_source", lambda *_args: source)
    merged, = merge_overlapping_evidence(records, root=tmp_path)
    assert merged["snapshot_verified"] is True
    assert merged["text"] == source.decode().rstrip("\n")
    assert merged["parent_evidence_ids"] == [item["evidence_id"] for item in records]
    assert merged["merged_from_count"] == 2 and merged["partial"] is False
    assert "merge_skipped_reason" not in merged


def test_metadata_only_merge_can_recover_after_prior_metadata_only_skip(monkeypatch, tmp_path):
    from pathlib import Path
    import local_ai_hub.evidence_merge as module

    source, records = _metadata_only_rag_records()
    monkeypatch.setattr(Path, "is_file", lambda _path: False)
    separate = merge_overlapping_evidence(records, root=tmp_path)
    assert len(separate) == 2
    monkeypatch.setattr(Path, "is_file", lambda _path: True)
    monkeypatch.setattr(module, "_read_verified_source", lambda *_args: source)
    recovered, = merge_overlapping_evidence(separate, root=tmp_path)
    assert recovered["snapshot_verified"] is True
    assert recovered["text"] == source.decode().rstrip("\n")
    assert recovered["parent_evidence_ids"] == [item["evidence_id"] for item in records]
    assert "merge_skipped_reason" not in recovered
