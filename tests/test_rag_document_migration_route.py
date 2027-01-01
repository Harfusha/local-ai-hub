from contextlib import closing

import pytest

from local_ai_hub.rag_document_migration import migrate_document_batch
from tests.test_desktop_document_migration import _ingest, _request_target, _store


def _retained(store, workspace):
    with closing(store._connect()) as con:
        return {
            table: [tuple(row) for row in con.execute(
                f"SELECT * FROM {table} WHERE workspace=? ORDER BY path", (workspace,))]
            for table in ("rag_documents", "files", "chunks")
        }


@pytest.mark.parametrize("fault", ["revision", "dimension", "short", "zero", "nonfinite", "nomic", "late_nomic"])
def test_document_migration_rejects_invalid_or_nomic_route(tmp_path, monkeypatch, fault):
    store, service, root, workspace, old_space, target_space = _store(tmp_path, monkeypatch)
    _ingest(store, root, workspace, title="Example", language="en", content="Synthetic document.")
    _request_target(store, service, workspace, target_space)
    service.calls.clear()
    before = _retained(store, workspace)
    assert before["chunks"]

    original_embed = service.embed

    def embed(texts, **kwargs):
        result = original_embed(texts, **kwargs)
        if fault == "revision":
            service.revision = "3" * 40
        elif fault == "dimension":
            result["embedding_dimension"] = 2
            result["embeddings"] = [[0.5, 0.5] for _ in texts]
        elif fault == "short":
            result["embeddings"] = [[0.5, 0.5] for _ in texts]
        elif fault == "late_nomic":
            monkeypatch.setattr(store, "_nomic_index_selected", lambda: True)
        elif fault == "zero":
            result["embeddings"] = [[0.0, 0.0, 0.0] for _ in texts]
        elif fault == "nonfinite":
            result["embeddings"] = [[float("nan"), 0.5, 0.75] for _ in texts]
        return result

    monkeypatch.setattr(service, "embed", embed)
    if fault == "nomic":
        monkeypatch.setattr(store, "_nomic_index_selected", lambda: True)

    assert migrate_document_batch(store, workspace) is False
    assert len(service.calls) == (0 if fault == "nomic" else 1)
    assert _retained(store, workspace) == before
    with closing(store._connect()) as con:
        spaces = con.execute("SELECT embedding_space FROM chunks WHERE workspace=?", (workspace,)).fetchall()
    assert spaces and all(row[0] == old_space for row in spaces)
