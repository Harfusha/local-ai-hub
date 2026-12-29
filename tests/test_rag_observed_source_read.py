from __future__ import annotations

from contextlib import closing
import hashlib
import os

import pytest

from local_ai_hub import rag_chunking as rag


def _meter(monkeypatch, reads, *, before_read=None, after_read=None, short=False):
    original = rag.os.fdopen

    class Measured:
        def __init__(self, source):
            self.source = source

        def __enter__(self):
            self.source.__enter__()
            return self

        def __exit__(self, *args):
            return self.source.__exit__(*args)

        def fileno(self):
            return self.source.fileno()

        def read(self, size):
            if before_read is not None:
                before_read()
            result = self.source.read(size)
            if short:
                result = result[:-1]
            reads.append((size, len(result)))
            if after_read is not None:
                after_read()
            return result

    monkeypatch.setattr(rag.os, "fdopen", lambda *args, **kwargs: Measured(original(*args, **kwargs)))


def _identity(path, raw, *, sha256=False):
    info = path.stat()
    return {
        "expected_hash": hashlib.sha1(raw, usedforsecurity=False).hexdigest(),
        "expected_size": info.st_size,
        "expected_mtime_ns": info.st_mtime_ns,
        **({"expected_sha256": hashlib.sha256(raw).hexdigest()} if sha256 else {}),
    }


def _read(path, limit, identity, *, final):
    if final:
        return rag._rag_source_still_current(path.parent, path.name, max_bytes=limit, **identity)
    return rag._read_bounded_file(path, limit, root=path.parent)


@pytest.mark.parametrize("size,limit", [(0, 0), (1, 128), (64, 2_000_000), (127, 128), (128, 128)])
def test_both_rag_boundaries_read_exact_size_plus_one(tmp_path, monkeypatch, size, limit):
    path = tmp_path / "source.txt"
    raw = b"x" * size
    path.write_bytes(raw)
    reads = []
    _meter(monkeypatch, reads)
    assert _read(path, limit, _identity(path, raw), final=False) == raw
    assert _read(path, limit, _identity(path, raw), final=True) is True
    assert _read(path, limit, _identity(path, raw, sha256=True), final=True) is True
    assert reads == [(size + 1, size)] * 3


@pytest.mark.parametrize("final", [False, True])
def test_oversized_descriptor_refused_before_any_payload_read(tmp_path, monkeypatch, final):
    path = tmp_path / "source.txt"
    raw = b"x" * 129
    path.write_bytes(raw)
    identity = _identity(path, raw)
    reads = []
    _meter(monkeypatch, reads)
    assert _read(path, 128, identity, final=final) is (False if final else None)
    assert reads == []


@pytest.mark.parametrize("final", [False, True])
def test_redirected_opened_descriptor_is_rejected_without_reading_foreign_bytes(
    tmp_path, monkeypatch, final,
):
    path = tmp_path / "source.txt"
    other = tmp_path / "other.txt"
    raw = b"original"
    path.write_bytes(raw)
    other.write_bytes(b"replaced")
    identity = _identity(path, raw)
    info = path.stat()
    os.utime(other, ns=(info.st_atime_ns, info.st_mtime_ns))
    original = rag.os.open

    def redirect(candidate, flags, *args, **kwargs):
        return original(other if candidate == path else candidate, flags, *args, **kwargs)

    monkeypatch.setattr(rag.os, "open", redirect)
    reads = []
    _meter(monkeypatch, reads)
    assert _read(path, 128, identity, final=final) is (False if final else None)
    assert reads == []


@pytest.mark.parametrize("final", [False, True])
@pytest.mark.parametrize("change", ["growth", "truncate"])
@pytest.mark.parametrize("timing", ["before", "after"])
def test_observed_growth_or_truncation_at_read_boundary_is_refused(
    tmp_path, monkeypatch, final, change, timing,
):
    path = tmp_path / "source.txt"
    raw = b"x" * 64
    path.write_bytes(raw)
    identity = _identity(path, raw, sha256=True)
    reads = []

    def edit():
        with path.open("r+b") as output:
            if change == "growth":
                output.seek(0, os.SEEK_END)
                output.write(b"y" * 100)
            else:
                output.truncate(12)

    _meter(monkeypatch, reads, **{f"{timing}_read": edit})
    assert _read(path, 2_000_000, identity, final=final) is (False if final else None)
    observed = 65 if timing == "before" and change == "growth" else (
        12 if timing == "before" else 64
    )
    assert reads == [(65, observed)]


@pytest.mark.parametrize("final", [False, True])
def test_short_read_never_certifies_an_incomplete_captured_file(tmp_path, monkeypatch, final):
    path = tmp_path / "source.txt"
    raw = b"x" * 64
    path.write_bytes(raw)
    identity = _identity(path, raw)
    reads = []
    _meter(monkeypatch, reads, short=True)
    assert _read(path, 2_000_000, identity, final=final) is (False if final else None)
    assert reads == [(65, 63)]


@pytest.mark.parametrize("final", [False, True])
def test_replacement_after_read_is_not_published_as_captured_file(tmp_path, monkeypatch, final):
    path = tmp_path / "source.txt"
    other = tmp_path / "new.txt"
    raw = b"x" * 64
    path.write_bytes(raw)
    other.write_bytes(b"y" * 64)
    identity = _identity(path, raw)
    info = path.stat()
    os.utime(other, ns=(info.st_atime_ns, info.st_mtime_ns))
    reads = []

    def replace():
        try:
            os.replace(other, path)
        except PermissionError:
            pytest.skip("platform denies replacing an open file")

    _meter(monkeypatch, reads, after_read=replace)
    assert _read(path, 2_000_000, identity, final=final) is (False if final else None)
    assert reads == [(65, 64)]


@pytest.mark.parametrize("sha256", [False, True])
def test_publish_digest_still_rejects_same_size_same_mtime_content_edit(tmp_path, monkeypatch, sha256):
    path = tmp_path / "source.txt"
    raw = b"x" * 64
    path.write_bytes(raw)
    info = path.stat()
    identity = _identity(path, raw, sha256=sha256)
    if sha256:
        # This is the existing explicit inventory SHA-256 authority; SHA-1
        # must neither replace it nor be used as an alternative.
        identity["expected_hash"] = hashlib.sha1(b"y" * 64, usedforsecurity=False).hexdigest()
    path.write_bytes(b"y" * 64)
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    assert path.stat().st_size == info.st_size and path.stat().st_mtime_ns == info.st_mtime_ns
    reads = []
    _meter(monkeypatch, reads)
    assert _read(path, 2_000_000, identity, final=True) is False
    assert reads == [(65, 64)]


def test_actual_incremental_rag_uses_one_bounded_read_and_one_publish_recheck(tmp_path, monkeypatch):
    from local_ai_hub import rag_maintenance
    from local_ai_hub.rag import RAGStore

    root = tmp_path / "repo"
    root.mkdir()
    raw = b"synthetic document for exact incremental RAG source receipt\n"
    path = root / "guide.md"
    path.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _cfg, *, operation, language=None: {
            "operation": operation, "language": language, "model": "fixture-model",
            "backend": "fixture-backend", "device": "cpu", "model_digest": "a" * 64,
        },
    )
    inputs = []

    class FakeEmbedding:
        def embed(self, texts, **_kwargs):
            inputs.extend(texts)
            return {
                "success": True, "space_id": "fixture-space", "embedding_space_id": "fixture-space",
                "model": "fixture-model", "backend": "fixture-backend", "device": "cpu",
                "model_digest": "a" * 64, "embeddings": [[1.0, 0.0, 0.0] for _ in texts],
            }

    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "fixture-model", "embedding_dimension": 3},
         "rag": {"extensions": [".md"], "dedup_near_duplicates": False, "max_file_bytes": 2_000_000}},
        services=FakeEmbedding(),
    )
    workspace = store.workspace_id(str(root))
    initial, final = [], []
    original_read = rag_maintenance._read_bounded_file
    original_final = rag_maintenance._rag_source_still_current

    def read(*args, **kwargs):
        with monkeypatch.context() as patch:
            _meter(patch, initial)
            return original_read(*args, **kwargs)

    def verify(*args, **kwargs):
        assert kwargs["expected_sha256"] == digest
        with monkeypatch.context() as patch:
            _meter(patch, final)
            return original_final(*args, **kwargs)

    monkeypatch.setattr(rag_maintenance, "_read_bounded_file", read)
    monkeypatch.setattr(rag_maintenance, "_rag_source_still_current", verify)
    result = store.index_paths_step(
        str(root), workspace=workspace, paths=["guide.md"], document_languages={"guide.md": "en"},
        expected_source_sha256={"guide.md": digest},
    )
    assert result["success"] is True
    assert result["processed_paths"] == ["guide.md"]
    assert result["processed_source_sha256"] == {"guide.md": digest}
    assert result["read_uncertain_paths"] == []
    assert inputs == [raw.decode()]
    assert initial == final == [(len(raw) + 1, len(raw))]
    assert store.indexed_paths(workspace=workspace, paths=["guide.md"]) == {"guide.md"}
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=? ORDER BY chunk_no",
            (workspace, "guide.md"),
        ).fetchall()
    assert [row[0] for row in rows] == [raw.decode()]
