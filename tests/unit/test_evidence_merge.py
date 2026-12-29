from local_ai_hub.evidence_merge import (
    merge_overlapping_evidence,
    merge_overlapping_line_ranges,
)
import local_ai_hub.services as services


def test_evidence_helpers_live_only_in_their_canonical_module():
    assert not hasattr(services, "merge_overlapping_evidence")
    assert not hasattr(services, "merge_overlapping_line_ranges")


def test_line_ranges_merge_overlap_adjacency_and_reversed_pairs():
    assert merge_overlapping_line_ranges(
        [(5, 7), (1, 2), (3, 3), (12, 10), ("invalid", 4)]
    ) == [(1, 3), (5, 7), (10, 12)]
    assert merge_overlapping_line_ranges([(1, 2), (4, 6)], max_gap=2) == [
        (1, 6)
    ]


def test_evidence_merge_uses_best_score_and_preserves_symbol_order():
    merged = merge_overlapping_evidence(
        [
            {"path": "src/a.py", "start_line": 2, "end_line": 3, "text": "b\nc", "score": 0.4, "symbol": "first"},
            {"path": "src/a.py", "start_line": 4, "end_line": 5, "text": "d\ne", "score": 0.8, "symbol": "second", "content": "old"},
            {"path": "src/b.py", "start_line": 1, "end_line": 1, "text": "separate", "score": 0.2},
        ]
    )

    assert len(merged) == 2
    assert merged[0]["path"] == "src/a.py"
    assert (merged[0]["start_line"], merged[0]["end_line"]) == (2, 5)
    assert merged[0]["text"] == merged[0]["content"] == "b\nc\nd\ne"
    assert merged[0]["score"] == 0.8
    assert merged[0]["symbol"] == "first, second"
    assert merged[1]["path"] == "src/b.py"


def test_evidence_merge_prefers_file_snapshot_when_root_contains_path(tmp_path):
    import hashlib

    source = tmp_path / "src" / "a.py"
    source.parent.mkdir()
    source.write_text("line 1\nline 2\nline 3\nline 4\n", encoding="utf-8")

    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    merged = merge_overlapping_evidence(
        [
            {"path": "src/a.py", "start_line": 2, "end_line": 2, "text": "stale", "content_hash": digest},
            {"path": "src/a.py", "start_line": 3, "end_line": 3, "text": "stale", "content_hash": digest},
        ],
        root=tmp_path,
    )

    assert merged[0]["text"] == "line 2\nline 3"


def test_evidence_merge_rejects_parent_and_absolute_paths(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "safe.py").write_text("safe line\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")

    evidence = [
        {"path": "../outside.txt", "start_line": 1, "end_line": 1, "text": "bad"},
        {"path": "/etc/passwd", "start_line": 1, "end_line": 1, "text": "bad"},
        {"path": "C:\\Windows\\System32\\cmd.exe", "start_line": 1, "end_line": 1, "text": "bad"},
        {"path": "safe.py", "start_line": 1, "end_line": 1, "text": "safe line"},
    ]

    merged = merge_overlapping_evidence(evidence, root=root)
    assert len(merged) == 1
    assert merged[0]["path"] == "safe.py"


def test_evidence_merge_does_not_merge_across_different_revisions():
    evidence = [
        {"path": "src/a.py", "start_line": 1, "end_line": 2, "text": "v1", "repository_revision": "rev_A"},
        {"path": "src/a.py", "start_line": 2, "end_line": 3, "text": "v2", "repository_revision": "rev_B"},
    ]
    merged = merge_overlapping_evidence(evidence)
    assert len(merged) == 2
    assert merged[0]["repository_revision"] == "rev_A"
    assert merged[1]["repository_revision"] == "rev_B"


def test_evidence_merge_does_not_merge_across_different_content_hashes():
    evidence = [
        {"path": "src/a.py", "start_line": 1, "end_line": 2, "text": "v1", "content_hash": "hash1"},
        {"path": "src/a.py", "start_line": 2, "end_line": 3, "text": "v2", "content_hash": "hash2"},
    ]
    merged = merge_overlapping_evidence(evidence)
    assert len(merged) == 2
    assert merged[0]["content_hash"] == "hash1"
    assert merged[1]["content_hash"] == "hash2"


def test_evidence_merge_lineage_and_id_provenance():
    evidence = [
        {"path": "src/a.py", "start_line": 1, "end_line": 2, "text": "line1\nline2", "evidence_id": "ev1", "score": 0.5},
        {"path": "src/a.py", "start_line": 2, "end_line": 3, "text": "line2\nline3", "evidence_id": "ev2", "score": 0.9},
    ]
    merged = merge_overlapping_evidence(evidence)
    assert len(merged) == 1
    assert merged[0]["evidence_id"].startswith("merged-")
    assert merged[0]["parent_evidence_ids"] == ["ev1", "ev2"]
    assert merged[0]["merged_from_count"] == 2
    assert merged[0]["score"] == 0.9


def test_git_evidence_provenance_survives_merge_and_detects_worktree_drift(tmp_path):
    import hashlib
    import subprocess

    from local_ai_hub.process_utils import clean_git_env

    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(tmp_path), "-c", "core.autocrlf=false", *args],
            env=clean_git_env(), timeout=10,
        )

    git("init", "--quiet")
    source = tmp_path / "sample.py"
    source.write_bytes(b"first\nsecond\n")
    git("add", "--", source.name)
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "-c", "commit.gpgSign=false", "commit", "--quiet", "-m", "fixture")
    head = git("rev-parse", "HEAD").decode("ascii").strip()
    blob = git("cat-file", "blob", f"{head}:{source.name}")
    assert blob == source.read_bytes()
    digest = hashlib.sha256(blob).hexdigest()
    records = [
        {"path": source.name, "start_line": n, "end_line": n, "text": line,
         "content_hash": digest, "repository_revision": head, "revision_verified": True,
         "source_kind": "git", "evidence_id": f"ev{n}", "score": n,
         "projection_recovery": {"path": source.name, "content_hash": digest, "start_line": n}}
        for n, line in enumerate(blob.decode().splitlines(), 1)
    ]
    clean, = merge_overlapping_evidence(records, root=tmp_path)
    assert clean["snapshot_verified"] is True and clean["revision_verified"] is True
    assert clean["text"] == "first\nsecond"
    assert clean["original_source_kind"] == "git"
    assert clean["repository_revision"] == head
    unverified, = merge_overlapping_evidence(
        [dict(item, revision_verified="false") for item in records], root=tmp_path,
    )
    assert unverified["snapshot_verified"] is True
    assert unverified["revision_verified"] is False
    assert clean["parent_evidence_ids"] == ["ev1", "ev2"]

    source.write_bytes(b"first\nchanged\n")
    assert git("status", "--porcelain") == b" M sample.py\n"
    dirty, = merge_overlapping_evidence(records, root=tmp_path)
    assert dirty["snapshot_verified"] is False and dirty["revision_verified"] is False
    assert dirty["freshness"] == "stale"
    assert dirty["fallback_reason"] == "disk_hash_mismatch"
    assert dirty["text"] == clean["text"]
    assert dirty["repository_revision"] == head
    assert not dirty.get("projection_recovery")
    assert not clean.get("projection_recovery")
    assert records[1]["projection_recovery"]["start_line"] == 2


def test_evidence_line_numbers_reject_negative_values_but_scores_preserve_signed_ranking():
    from local_ai_hub.evidence_merge import _safe_line_number, _safe_score

    for value in (True, False, float("nan"), float("inf"), float("-inf")):
        assert _safe_line_number(value, default=-1) == -1
        assert _safe_score(value, default=3.0) == 3.0
    assert merge_overlapping_line_ranges([(-1, 2), (3, "-4"), (5, 6)]) == [(5, 6)]
    merged, = merge_overlapping_evidence([
        {"path": "a.py", "start_line": 1, "end_line": 1, "score": -0.75},
        {"path": "a.py", "start_line": 2, "end_line": 2, "score": "-0.25"},
    ])
    assert merged["score"] == -0.25


def test_evidence_merge_falls_back_when_disk_hash_mismatches(tmp_path):
    import hashlib

    source = tmp_path / "src" / "a.py"
    source.parent.mkdir()
    source.write_text("modified on disk line 1\nmodified line 2\n", encoding="utf-8")

    stale_hash = hashlib.sha256(b"original content").hexdigest()
    evidence = [
        {"path": "src/a.py", "start_line": 1, "end_line": 1, "text": "orig1", "content_hash": stale_hash},
        {"path": "src/a.py", "start_line": 2, "end_line": 2, "text": "orig2", "content_hash": stale_hash},
    ]

    merged = merge_overlapping_evidence(evidence, root=tmp_path)
    assert len(merged) == 1
    # Since disk file does not match stale_hash, disk must NOT be read, in-memory lines must be used
    assert merged[0]["text"] == "orig1\norig2"
    assert merged[0]["snapshot_verified"] is False
    assert merged[0]["freshness"] == "stale"
    assert merged[0]["fallback_reason"] == "disk_hash_mismatch"


def test_evidence_merge_linear_scaling_and_safe_numeric_validation():
    # NaN score, bool start_line, negative values, and thousands of segments in linear time
    evidence = [
        {
            "path": "src/big.py",
            "start_line": i,
            "end_line": i + 1,
            "text": f"line_{i}\nline_{i+1}",
            "score": float("nan") if i % 2 == 0 else 0.5,
        }
        for i in range(1, 1000)
    ]
    # Malformed entry with boolean lines and string scores
    evidence.append({
        "path": "src/big.py",
        "start_line": True,  # bool must not crash
        "end_line": "invalid",
        "score": float("inf"),
        "text": "bad",
    })

    merged = merge_overlapping_evidence(evidence)
    assert len(merged) == 1
    assert merged[0]["path"] == "src/big.py"
    assert merged[0]["start_line"] == 1
    assert merged[0]["score"] == 0.5


def test_evidence_merge_bounded_file_read_and_symlink_protection(tmp_path):
    import hashlib

    root = tmp_path / "repo"
    root.mkdir()
    target = root / "large.py"
    # The file-size guard is reached only with hash-bound evidence;
    # unverified records correctly take the missing_content_hash fallback.
    target.write_bytes(b"A" * (11 * 1024 * 1024))
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    evidence = [
        {"path": "large.py", "start_line": 1, "end_line": 2, "text": "chunk1", "content_hash": digest},
        {"path": "large.py", "start_line": 2, "end_line": 3, "text": "chunk2", "content_hash": digest},
    ]
    merged = merge_overlapping_evidence(evidence, root=root)
    assert len(merged) == 1
    assert merged[0]["fallback_reason"] == "file_too_large"
    assert merged[0]["snapshot_verified"] is False




def test_unhashed_evidence_never_replaced_by_current_disk(tmp_path):
    source = tmp_path / "a.py"
    source.write_text("new line 1\nnew line 2\n", encoding="utf-8")
    records = [
        {"path": "a.py", "start_line": 1, "end_line": 1, "text": "original line 1"},
        {"path": "a.py", "start_line": 2, "end_line": 2, "text": "original line 2"},
    ]
    merged = merge_overlapping_evidence(records, root=tmp_path)
    assert merged[0]["text"] == "original line 1\noriginal line 2"
    assert merged[0]["snapshot_verified"] is False
    assert merged[0]["freshness"] == "unverified"
    assert merged[0]["fallback_reason"] == "missing_content_hash"


def test_large_merged_range_reports_exact_omitted_lines():
    merged = merge_overlapping_evidence([
        {"path": "a.py", "start_line": 1, "end_line": 2, "text": "one\ntwo"},
        {"path": "a.py", "start_line": 2, "end_line": 50005, "text": "two"},
    ])
    assert len(merged) == 1
    assert merged[0]["start_line"] == 1
    assert merged[0]["end_line"] == merged[0]["returned_end_line"] == 2
    assert merged[0]["original_end_line"] == 50005
    assert merged[0]["omitted_lines"] == 50_003
    assert merged[0]["truncated"] is True
    assert merged[0]["truncation_reason"] == "unverified_in_memory_gap"


def test_single_oversized_evidence_item_is_partial_and_recoverable(tmp_path):
    import hashlib

    source = tmp_path / "sample.py"
    source.write_text("\n".join(f"line-{n}" for n in range(1, 50_008)) + "\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    item = merge_overlapping_evidence([{
        "path": "sample.py",
        "start_line": 1,
        "end_line": 50_007,
        "text": "stale evidence",
        "content_hash": digest,
        "repository_revision": "abc123",
        "source_kind": "FTS",
    }], root=tmp_path)[0]

    assert item["partial"] is True
    assert item["truncated"] is True
    assert item["end_line"] == item["returned_end_line"] == 50_000
    assert item["requested_end_line"] == item["original_end_line"] == 50_007
    assert item["omitted_lines"] == 7
    assert item["snapshot_verified"] is True
    assert item["revision_verified"] is False
    assert item["read_at"] > 0
    assert item["slice_recovery"] == {
        "path": "sample.py",
        "start_line": 50_001,
        "end_line": 50_007,
        "content_hash": digest,
        "repository_revision": "abc123",
    }


def test_single_oversized_evidence_recovery_stops_at_verified_eof(tmp_path):
    import hashlib

    source = tmp_path / "sample.py"
    source.write_text("\n".join(f"line-{n}" for n in range(1, 50_006)) + "\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    item = merge_overlapping_evidence([{
        "path": "sample.py",
        "start_line": 1,
        "end_line": 50_007,
        "text": "stale evidence",
        "content_hash": digest,
        "source_kind": "FTS",
    }], root=tmp_path)[0]

    assert item["partial"] is True
    assert item["requested_end_line"] == 50_007
    assert item["returned_end_line"] == item["end_line"] == 50_000
    assert item["omitted_lines"] == 5
    assert item["slice_recovery"]["start_line"] == 50_001
    assert item["slice_recovery"]["end_line"] == 50_005


def test_missing_file_does_not_claim_snapshot_or_recovery(tmp_path):
    item = merge_overlapping_evidence([{
        "path": "missing.py",
        "start_line": 1,
        "end_line": 50_001,
        "text": "stale evidence",
        "content_hash": "a" * 64,
        "source_kind": "FTS",
    }], root=tmp_path)[0]

    assert item["partial"] is True
    assert item["snapshot_verified"] is False
    assert item["slice_recovery"] is None
    assert item["text"] == "stale evidence"
    assert item["returned_end_line"] == 1
    assert item["omitted_lines"] == 50_000
    assert item["truncation_reason"] == "unverified_in_memory_gap"



def test_verified_large_snapshot_advertises_hash_bound_recovery(tmp_path):
    import hashlib

    source = tmp_path / "sample.py"
    source.write_text("\n".join(f"line-{n}" for n in range(1, 50_008)) + "\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    records = [
        {"path": "sample.py", "start_line": 1, "end_line": 2, "text": "stale",
         "content_hash": digest, "repository_revision": "abc123", "source_kind": "FTS"},
        {"path": "sample.py", "start_line": 2, "end_line": 50_007, "text": "stale",
         "content_hash": digest, "repository_revision": "abc123", "source_kind": "FTS"},
    ]
    item = merge_overlapping_evidence(records, root=tmp_path)[0]
    assert item["snapshot_verified"] is True
    assert item["partial"] is True
    assert item["read_at"] > 0
    assert item["original_source_kind"] == "FTS"
    assert item["revision_verified"] is False  # Digest cannot prove Git revision.
    assert item["requested_end_line"] == 50_007
    assert item["returned_end_line"] == 50_000
    assert item["omitted_lines"] == 7
    assert item["slice_recovery"] == {
        "path": "sample.py",
        "start_line": 50_001,
        "end_line": 50_007,
        "content_hash": digest,
        "repository_revision": "abc123",
    }


def test_unverified_large_snapshot_discloses_missing_recovery(tmp_path):
    source = tmp_path / "sample.py"
    source.write_text("new contents\n", encoding="utf-8")
    merged = merge_overlapping_evidence([
        {"path": "sample.py", "start_line": 1, "end_line": 2, "text": "a\nb"},
        {"path": "sample.py", "start_line": 2, "end_line": 50_002, "text": "b"},
    ], root=tmp_path)
    item = merged[0]
    assert item["partial"] is True
    assert item["slice_recovery"] is None
    assert item["snapshot_verified"] is False
    assert item["end_line"] == item["returned_end_line"] == 2
    assert item["omitted_lines"] == 50_000
    assert item["truncation_reason"] == "unverified_in_memory_gap"


def test_evidence_disk_read_rejects_inner_symlink(tmp_path):
    root = tmp_path / "repo"
    outside = tmp_path / "outside.py"
    root.mkdir()
    outside.write_text("secret outside\n", encoding="utf-8")
    link = root / "link.py"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        return
    import hashlib

    digest = hashlib.sha256(outside.read_bytes()).hexdigest()
    merged = merge_overlapping_evidence([
        {"path": "link.py", "start_line": 1, "end_line": 1, "text": "original",
         "content_hash": digest},
        {"path": "link.py", "start_line": 2, "end_line": 2, "text": "original 2",
         "content_hash": digest},
    ], root=root)
    assert merged == []
