from contextlib import closing

import pytest

from local_ai_hub.rag_document_migration import migrate_document_batch
from tests.test_desktop_document_migration import (
    _document_vectors, _ingest, _request_target, _store,
)


@pytest.mark.parametrize("change", ["owner_during_embed", "added_chunk", "changed_ordinal", "owned_initially"])
def test_document_migration_fences_concurrent_ownership_and_chunk_roster(tmp_path, monkeypatch, change):
    store, service, root, workspace, old_space, target_space = _store(tmp_path, monkeypatch)
    title = "Synthetic document"
    path = f"doc:{title}"
    _ingest(store, root, workspace, title=title, language="en", content="Short synthetic document.")
    _request_target(store, service, workspace, target_space)
    service.calls.clear()
    before = _document_vectors(store, workspace, title)
    assert len(before) == 1

    def mutate(*_args):
        with closing(store._connect()) as con, con:
            if change in ("owner_during_embed", "owned_initially"):
                con.execute(
                    "INSERT INTO project_file_owners(workspace,root,path) VALUES(?,?,?)",
                    (workspace, str(root.resolve()), path),
                )
            elif change == "added_chunk":
                con.execute(
                    "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
                    "SELECT workspace,path,1,content_hash,text,embedding,embedding_space FROM chunks "
                    "WHERE workspace=? AND path=? AND chunk_no=0",
                    (workspace, path),
                )
            else:
                con.execute(
                    "UPDATE chunks SET chunk_no=1 WHERE workspace=? AND path=? AND chunk_no=0",
                    (workspace, path),
                )

    if change == "owned_initially":
        mutate()
    else:
        service.before_return = mutate

    assert migrate_document_batch(store, workspace) is False
    assert len(service.calls) == (0 if change == "owned_initially" else 1)
    after = _document_vectors(store, workspace, title)
    assert all(row[3] == old_space for row in after)
    if change == "added_chunk":
        assert [row[0] for row in after] == [0, 1]
    elif change == "changed_ordinal":
        assert [row[0] for row in after] == [1]
    else:
        assert after == before
        with closing(store._connect()) as con:
            assert con.execute(
                "SELECT COUNT(*) FROM project_file_owners WHERE workspace=? AND path=?",
                (workspace, path),
            ).fetchone()[0] == 1
    with closing(store._connect()) as con:
        assert con.execute(
            "SELECT chunk_count FROM files WHERE workspace=? AND path=?", (workspace, path),
        ).fetchone()[0] == 1
        assert store._stored_workspace_reindex_target(con, workspace) == target_space


@pytest.mark.parametrize("change", ["gap", "empty"])
def test_unselected_sibling_prevents_false_document_completion(tmp_path, monkeypatch, change):
    monkeypatch.setattr("local_ai_hub.rag_document_migration._INDEX_EMBED_BATCH_SIZE", 1)
    store, service, root, workspace, _, target = _store(tmp_path, monkeypatch)
    _ingest(store, root, workspace, title="Large", language="de", content="synthetic " * 180)
    _request_target(store, service, workspace, target)
    before = _document_vectors(store, workspace, "Large")
    assert len(before) == 2

    def change_sibling(_texts):
        with closing(store._connect()) as con, con:
            assignment = "chunk_no=2" if change == "gap" else "embedding='[]', embedding_space=''"
            con.execute(
                f"UPDATE chunks SET {assignment} WHERE workspace=? AND path='doc:Large' AND chunk_no=1",
                (workspace,),
            )

    service.before_return = change_sibling
    assert migrate_document_batch(store, workspace) is False
    after = _document_vectors(store, workspace, "Large")
    assert after[0] == before[0]
    assert (after[1][0] == 2 if change == "gap" else after[1][2] == "[]")
    with closing(store._connect()) as con:
        assert store._stored_workspace_reindex_target(con, workspace) == target
