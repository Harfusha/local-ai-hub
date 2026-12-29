"""Exact managed source-coordinate verification without repeated UTF-8 prefixes."""
from __future__ import annotations

from contextlib import closing
import hashlib
import struct
import threading
import time

import pytest

from local_ai_hub import rag_structural_retrieval as retrieval, reranker_contracts
from local_ai_hub.rag_structural_index import _embedding_text, _sha, managed_chunk_hash
from local_ai_hub.rag_structural_spans import STRUCTURAL_CONTEXT_PROTOCOL
from test_managed_structural_index import prepared, update, rows, service


def _seed(prepared, parts):
    root, _, store, _, owner, _, _ = prepared
    file = root / "all.py"
    file.write_bytes(b"x")
    assert update(store, root, "all.py")["success"]
    workspace = store.workspace_id(str(root))
    existing = rows(store, root, "files", "path")[0]
    text = "".join(parts)
    raw = text.encode("utf-8")
    assert len(raw) <= 2_000_000 and all(0 < len(part) <= 4500 for part in parts)
    file.write_bytes(raw)
    source_sha = _sha(raw)
    file_hash = "f" * 64
    context = "Context\n"
    vector = struct.pack("=384f", 1., *([0.] * 383))
    char_offset = byte_offset = 0
    chunks, spans, cas, items = [], [], [], []
    starts = []
    for index, part in enumerate(parts):
        part_bytes = part.encode("utf-8")
        normalized = _embedding_text(context + part)
        chunk_hash = managed_chunk_hash(
            store._managed_structural_identity, "all.py", existing[6], existing[7],
            _sha(("passage: " + normalized).encode("utf-8")),
        )
        chunks.append((workspace, "all.py", index, chunk_hash, part, vector, "a" * 64))
        spans.append((workspace, "all.py", index, STRUCTURAL_CONTEXT_PROTOCOL, source_sha,
                      char_offset, char_offset + len(part), byte_offset, byte_offset + len(part_bytes),
                      _sha(part_bytes), context, _sha(context.encode("utf-8")),
                      _sha((context + part).encode("utf-8"))))
        cas.append((file_hash, "a" * 64, index, normalized, vector, 0.0))
        items.append({"path": "all.py", "chunk_no": index, "content_hash": chunk_hash,
                      "text": part, "embedding_score": 1.})
        starts.append((char_offset, byte_offset))
        char_offset += len(part)
        byte_offset += len(part_bytes)
    # Exact synthetic stored structural rows, matching the existing managed
    # large-keyset fixture strategy. No real encoder or model weights.
    with closing(store._connect()) as con, con:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("DELETE FROM chunks WHERE workspace=?", (workspace,))
        con.execute("UPDATE files SET size=?,content_hash=?,source_hash=?,chunk_count=? WHERE workspace=?",
                    (len(raw), file_hash, hashlib.sha1(raw, usedforsecurity=False).hexdigest(),
                     len(parts), workspace))
        con.executemany("INSERT INTO chunks VALUES(?,?,?,?,?,?,?)", chunks)
        con.executemany("INSERT INTO rag_structural_spans VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", spans)
        con.executemany("INSERT INTO content_rag_chunks VALUES(?,?,?,?,?,?)", cas)
    with closing(store._connect()) as con:
        generation = store._workspace_index_generation(con, workspace)
        publication = store._workspace_publication(con, workspace, generation)
    assert publication is not None
    return store, workspace, owner, file, items, starts, source_sha, generation, publication


def _count_source_prefixes(monkeypatch):
    sizes = []
    reads = []
    original_read = retrieval._read_source

    class CountedText(str):
        def __getitem__(self, key):
            value = super().__getitem__(key)
            return CountedText(value) if isinstance(key, slice) else value

        def encode(self, *args, **kwargs):
            sizes.append(len(self))
            return super().encode(*args, **kwargs)

    class CountedRaw(bytes):
        def decode(self, *args, **kwargs):
            return CountedText(super().decode(*args, **kwargs))

    def observed_read(root, path):
        raw, identity = original_read(root, path)
        reads.append((root, path))
        return CountedRaw(raw), identity

    monkeypatch.setattr(retrieval, "_read_source", observed_read)
    return sizes, reads


def _verify(seed, positions, **kwargs):
    store, workspace, _, _, items, _, _, generation, publication = seed
    result = {"success": True, "results": [items[index] for index in positions]}
    return retrieval.verify_managed_results(store, workspace, result, generation, publication, **kwargs)


def test_large_actual_managed_page_encodes_each_prefix_character_at_most_once(prepared, monkeypatch):
    parts = [f"slot-{i:04d} " + ("příliš žluťoučký kůň 😀 " * 110) + "\n" for i in range(400)]
    seed = _seed(prepared, parts)
    _, _, owner, _, items, starts, source_sha, _, _ = seed
    before_calls = len(owner.calls)
    sizes, reads = _count_source_prefixes(monkeypatch)
    positions = list(reversed(range(200, 400)))
    result = _verify(seed, positions)
    assert result["success"] and result["coverage"] == "recorded_managed_structural"
    assert result["whole_source_current_verified"] is False
    assert [row["chunk_no"] for row in result["results"]] == positions
    for index, row in zip(positions, result["results"]):
        char, byte = starts[index]
        assert row["text"] == items[index]["text"] and row["content_hash"] == items[index]["content_hash"]
        assert row["source_sha256"] == source_sha and row["source_current_verified"] is True
        assert (row["start_char"], row["start_byte"]) == (char, byte)
        assert row["end_char"] == char + len(parts[index])
        assert row["end_byte"] == byte + len(parts[index].encode("utf-8"))
    assert len(reads) == 1 and len(owner.calls) == before_calls
    assert len(sizes) == 200 and sum(sizes) == starts[399][0]


def test_unicode_crlf_out_of_order_duplicate_starts_keep_exact_raw_window(prepared, monkeypatch):
    parts = [f"{i} čé e combining e\u0301 😀\r\n" for i in range(12)]
    seed = _seed(prepared, parts)
    _, _, owner, _, items, starts, _, _, _ = seed
    positions = [9, 0, 9, 3, 7]
    # The window is in stored context+raw coordinates. Its projected byte
    # coordinates must remain exact even for multi-byte and combining chars.
    context_len = len("Context\n")
    items[9]["rerank_window"] = {"start_char": context_len + 2,
                                 "end_char": context_len + 7,
                                 "coordinate_space": "stored_candidate_text",
                                 "protocol": reranker_contracts.WINDOW_PROTOCOL}
    before_calls = len(owner.calls)
    sizes, reads = _count_source_prefixes(monkeypatch)
    result = _verify(seed, positions)
    assert [row["chunk_no"] for row in result["results"]] == positions
    for index, row in zip(positions, result["results"]):
        assert (row["start_char"], row["start_byte"]) == starts[index]
        assert row["text"] == parts[index] and row["source_current_verified"]
        if index == 9:
            char, byte = starts[9]
            assert row["rerank_context_only"] is False
            assert row["rerank_window"] == {
                "text": parts[9][2:7], "start_char": char+2, "end_char": char+7,
                "start_byte": byte+len(parts[9][:2].encode("utf-8")),
                "end_byte": byte+len(parts[9][:7].encode("utf-8")),
                "coordinate_space": "original_source", "protocol": reranker_contracts.WINDOW_PROTOCOL,
            }
    assert len(reads) == 1 and len(owner.calls) == before_calls
    # Zero and repeated start positions require no new encoding.
    assert len(sizes) == 3 and sum(sizes) == starts[9][0]


@pytest.mark.parametrize("forged", ["bytes", "characters"])
def test_identical_text_at_another_occurrence_does_not_authorize_wrong_offset(prepared, forged):
    parts = ["identical č😀\r\n"] * 8
    seed = _seed(prepared, parts)
    store, workspace, _, _, _, starts, _, _, _ = seed
    with closing(store._connect()) as con, con:
        if forged == "bytes":
            start = starts[5][1]
            con.execute("UPDATE rag_structural_spans SET start_byte=?,end_byte=? WHERE workspace=? AND path='all.py' AND chunk_no=2",
                        (start, start+len(parts[2].encode("utf-8")), workspace))
        else:
            start = starts[5][0]
            con.execute("UPDATE rag_structural_spans SET start_char=?,end_char=? WHERE workspace=? AND path='all.py' AND chunk_no=2",
                        (start, start+len(parts[2]), workspace))
    # Both raw slices still have identical text and the same source digest.
    # Only the exact character-to-byte relationship proves the occurrence.
    with pytest.raises(RuntimeError, match="managed selected original source changed"):
        _verify(seed, [7, 2, 0])


def test_stale_source_is_refused_before_any_prefix_encoding(prepared, monkeypatch):
    seed = _seed(prepared, ["one char č\n", "two char 😀\n"])
    _, _, _, file, _, _, _, _, _ = seed
    file.write_text("changed source", encoding="utf-8")
    sizes, reads = _count_source_prefixes(monkeypatch)
    with pytest.raises(RuntimeError, match="managed selected original source changed"):
        _verify(seed, [1, 0])
    assert len(reads) == 1 and not sizes


def test_invalid_utf8_source_remains_strictly_refused(prepared):
    seed = _seed(prepared, ["one char č\n", "two char 😀\n"])
    _, _, _, file, _, _, _, _, _ = seed
    file.write_bytes(b"\xff")
    with pytest.raises(UnicodeDecodeError):
        _verify(seed, [1])


@pytest.mark.parametrize("stopped", ["deadline", "cancel", "publication"])
def test_no_partial_results_after_deadline_cancel_or_new_publication(prepared, monkeypatch, stopped):
    seed = _seed(prepared, ["one č\n", "two 😀\n", "three e\u0301\n"])
    store, workspace, _, _, _, _, _, _, _ = seed
    original_read = retrieval._read_source
    event = threading.Event()
    reads = []
    kwargs = {}
    if stopped == "deadline":
        kwargs["deadline"] = time.perf_counter() - 1
    elif stopped == "cancel":
        kwargs["cancel_event"] = event

    def observed_read(root, path):
        result = original_read(root, path)
        reads.append(path)
        if stopped == "cancel":
            event.set()
        elif stopped == "publication":
            with closing(store._connect()) as con, con:
                store._bump_workspace_index_generation(con, workspace)
        return result

    monkeypatch.setattr(retrieval, "_read_source", observed_read)
    expected = "managed publication unavailable" if stopped == "deadline" else "managed publication changed during evidence verification"
    with pytest.raises(RuntimeError, match=expected):
        _verify(seed, [2, 0, 1], **kwargs)
    assert len(reads) == (0 if stopped == "deadline" else 1)
