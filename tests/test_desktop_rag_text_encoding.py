from __future__ import annotations

import codecs
from contextlib import closing
import hashlib

import pytest

from local_ai_hub.rag import RAGStore
from local_ai_hub.rag_text import decode_rag_text, source_override_matches


class _EmbeddingStub:
    space_id = "test-embedding-space"

    def embed(self, texts, **_kwargs):
        return {
            "success": True,
            "space_id": self.space_id,
            "embedding_space_id": self.space_id,
            "model": "test-embedding-model",
            "backend": "test-backend",
            "device": "cpu",
            "model_digest": "a" * 64,
            "embeddings": [[1.0, 0.0, 0.0] for _ in texts],
        }


@pytest.fixture(autouse=True)
def _qualified_embedding_route(monkeypatch):
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None: {
            "operation": operation,
            "language": language,
            "model": "test-embedding-model",
            "backend": "test-backend",
            "device": "cpu",
            "model_digest": "a" * 64,
        },
    )


@pytest.mark.parametrize(
    ("bom", "encoding"),
    [
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
        (codecs.BOM_UTF32_LE, "utf-32-le"),
        (codecs.BOM_UTF32_BE, "utf-32-be"),
    ],
)
def test_full_and_incremental_index_decode_bom_and_keep_raw_hash(tmp_path, bom, encoding):
    decoded = "public class Café {\n  int answer = 42;\n}\n"
    raw = bom + decoded.encode(encoding)
    root = tmp_path / encoding
    root.mkdir()
    path = root / "source.txt"
    path.write_bytes(raw)
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "test-embedding", "embedding_dimension": 3},
            "rag": {"extensions": [".txt"], "dedup_near_duplicates": False},
        },
        services=_EmbeddingStub(),
    )
    workspace = store.workspace_id(str(root))

    full = store.index(str(root), document_languages={"source.txt": "en"})

    assert full["success"] is True
    with closing(store._connect()) as con:
        full_file = con.execute(
            "SELECT source_hash FROM files WHERE workspace=? AND path='source.txt'",
            (workspace,),
        ).fetchone()
        full_text = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path='source.txt' ORDER BY chunk_no",
            (workspace,),
        ).fetchall()
    assert full_file[0] == hashlib.sha1(raw, usedforsecurity=False).hexdigest()
    assert "".join(row[0] for row in full_text) == decoded
    assert all("\x00" not in row[0] for row in full_text)

    changed = "public class Café {\n  int answer = 43;\n}\n"
    changed_raw = bom + changed.encode(encoding)
    path.write_bytes(changed_raw)
    legacy_override = "\n".join(changed_raw.decode("utf-8", errors="replace").splitlines())
    incremental = store.index_paths_step(
        str(root), workspace=workspace, paths=["source.txt"],
        content_overrides={"source.txt": legacy_override},
        document_languages={"source.txt": "en"},
    )

    assert incremental["success"] is True
    assert incremental["processed_paths"] == ["source.txt"]
    assert incremental["read_uncertain_paths"] == []
    with closing(store._connect()) as con:
        incremental_file = con.execute(
            "SELECT source_hash FROM files WHERE workspace=? AND path='source.txt'",
            (workspace,),
        ).fetchone()
        incremental_text = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path='source.txt' ORDER BY chunk_no",
            (workspace,),
        ).fetchall()
    assert incremental_file[0] == hashlib.sha1(changed_raw, usedforsecurity=False).hexdigest()
    assert "".join(row[0] for row in incremental_text) == changed
    assert all("\x00" not in row[0] for row in incremental_text)


def test_splitlines_cached_override_matches_live_unicode_separators():
    raw = "alpha\x1cbeta\x1dgamma\x1e delta\x85omega".encode("utf-8")
    decoded = decode_rag_text(raw)
    assert decoded is not None
    cached = "\n".join(raw.decode("utf-8", errors="replace").splitlines())

    assert source_override_matches(raw, decoded, cached)
    assert cached != decoded


def test_mixed_cr_and_crlf_normalize_to_cached_source_lines():
    raw = b"alpha\r\r\nbeta\rgamma\r\n"
    decoded = decode_rag_text(raw)
    cached = "\n".join(raw.decode("utf-8", errors="replace").splitlines())

    assert decoded == "alpha\n\nbeta\ngamma\n"
    assert source_override_matches(raw, decoded, cached)


def test_bom_legacy_override_must_be_derived_from_current_raw_bytes():
    raw = codecs.BOM_UTF16_LE + "current text\n".encode("utf-16-le")
    decoded = decode_rag_text(raw)
    assert decoded == "current text\n"

    assert source_override_matches(
        raw, decoded, "\n".join(raw.decode("utf-8", errors="replace").splitlines()),
    )
    assert not source_override_matches(raw, decoded, "stale text")


def test_actual_nul_is_not_silently_removed_or_sent_to_indexer():
    assert decode_rag_text(b"ordinary\x00binary") is None
