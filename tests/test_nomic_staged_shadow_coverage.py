from contextlib import closing, contextmanager
import hashlib
from pathlib import Path
import sqlite3
import struct

import pytest

from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
from local_ai_hub.nomic_shadow_producer import _owner_receipt_sha256, produce_nomic_shadow_final_index_set
from local_ai_hub.nomic_shadow_producer import _route
from local_ai_hub.cache import stable_hash
from local_ai_hub.rag_chunking import _fragment_hash
from local_ai_hub.rag_index import RAGIndexMixin
from tests.test_audit_round3_rag import FixtureStore, FixtureEmbeddings
from tools.nomic_staged_shadow_coverage import verify_staged_nomic_shadow_coverage
from tools.embedding_reset import RESET_VERSION


class _Owner:
    def __init__(self):
        self._receipt = None
        self.terminal = None

    @contextmanager
    def candidate_shadow_session(self, deadline, should_stop):
        self._session_deadline, self._session_should_stop = deadline, should_stop
        self._receipt = {"model": NOMIC_V2_MOE_MODEL, "model_digest": NOMIC_Q5_SHA256,
                         "device": "cpu", "runtime_fingerprint": "a" * 64,
                         "native_process_identity": (123, 456),
                         "candidate_shadow_session_id": "b" * 32}
        yield self
        self.terminal = {"schema": "hub-nomic-shadow-terminal-owner-receipt/1",
                         "session_id": "b" * 32,
                         "startup_receipt_sha256": _owner_receipt_sha256(self._receipt),
                         "runtime_fingerprint": "a" * 64, "model_digest": NOMIC_Q5_SHA256,
                         "device": "cpu", "native_process_identity": (123, 456),
                         "terminal_ns": 123456789, "cleanup_confirmed": True}
        self._receipt = None

    def candidate_shadow_terminal_receipt(self):
        return self.terminal

    def document_token_count(self, text, **kwargs):
        return len(text.split()) + 2

    def embed(self, texts, **kwargs):
        return {"success": True, "embeddings": [[1.0] + [0.0] * 255 for _ in texts]}


class _CandidateSQLiteFixture:
    """Offline candidate artifact fixture; no runtime store or connection guard bypass."""
    def __init__(self, config, *, source):
        shadow = config["nomic_candidate_shadow"]
        self.db_path = Path(shadow["staging_db_path"])
        self._nomic_candidate_shadow_identity = shadow["identity"]
        self.index_fingerprint = shadow["identity"]["identity_sha256"]
        identity = shadow["identity"]
        with closing(sqlite3.connect(source.db_path)) as old, closing(
                sqlite3.connect(self.db_path)) as new:
            old.backup(new)
            new.execute("INSERT OR REPLACE INTO rag_meta VALUES(?,?)",
                        ("index_fingerprint", self.index_fingerprint))
            workspaces = [r[0] for r in new.execute("SELECT DISTINCT workspace FROM files")]
            for ws in workspaces:
                new.execute("INSERT OR REPLACE INTO rag_meta VALUES(?,?)",
                            (RAGIndexMixin._workspace_embedding_space_key(ws), identity["embedding_space_id"]))
            for ws, path, language, source_hash in new.execute(
                    "SELECT workspace,path,language,source_hash FROM files").fetchall():
                route = RAGIndexMixin._document_route_id(_route(identity, language))
                new.execute("UPDATE files SET route_id=?,content_hash=? WHERE workspace=? AND path=?",
                            (route, stable_hash({"content_hash": source_hash, "language": language,
                                                 "route_id": route}), ws, path))
                standalone = new.execute("SELECT 1 FROM rag_documents WHERE workspace=? AND path=?",
                                         (ws, path)).fetchone() is not None
                new.execute("UPDATE rag_documents SET route_id=? WHERE workspace=? AND path=?", (route, ws, path))
                for ordinal, text in new.execute(
                        "SELECT chunk_no,text FROM chunks WHERE workspace=? AND path=?", (ws, path)).fetchall():
                    digest = _fragment_hash(text)
                    if not standalone:
                        digest = stable_hash({"chunk_hash": digest, "language": language, "route_id": route})
                    new.execute("""UPDATE chunks SET content_hash=?,embedding_space=?,embedding=?
                        WHERE workspace=? AND path=? AND chunk_no=?""",
                        (digest, identity["embedding_space_id"], struct.pack("<256f", 1.0, *([0.0] * 255)),
                         ws, path, ordinal))
            new.commit()

    def _connect(self):
        return sqlite3.connect(self.db_path)

    def _embedding_retrieval_route(self, operation, *, language):
        return _route(self._nomic_candidate_shadow_identity, language)

    def require_workspace_root_metadata(self, **kwargs):
        pass

    def index(self, *args, **kwargs):
        return {"success": True}

    def ingest_document(self, *, workspace, title, content, **kwargs):
        from local_ai_hub.rag_workspaces import _write_original_document_source

        path = "doc:" + title
        with closing(self._connect()) as con:
            root_sha, metadata = con.execute(
                "SELECT root_path_sha256,metadata_json FROM rag_original_sources WHERE workspace=? AND path=?",
                (workspace, path)).fetchone()
            con.execute("DELETE FROM rag_original_sources WHERE workspace=? AND path=?", (workspace, path))
            receipt = _write_original_document_source(
                con, workspace=workspace, path=path, root_path_sha256=root_sha, raw_content=content,
                indexed_input=f"Title: {title}\nContent:\n{content.strip()}", title=title, metadata_json=metadata)
            con.commit()
        return {"success": True, "source_receipt": receipt.to_dict(), "embedded": True,
                "degraded": False, "chunks_ingested": 1, "embedded_chunks": 1}


@pytest.fixture
def staged(tmp_path):
    return _build_stage(tmp_path)


def _build_stage(tmp_path, *, inverted_order=False):
    state = tmp_path / "state"
    config = {"server": {"state_dir": str(state)}, "models": {}, "rag": {}}
    store = FixtureStore(config, FixtureEmbeddings())
    roots, entries, sources = {}, [], {}
    for workspace in ("workspace-a", "workspace-b"):
        root = tmp_path / workspace
        root.mkdir()
        (root / "example.py").write_text("def example():\n    return 42\n", encoding="utf-8")
        roots[workspace] = str(root)
        assert store.index(str(root), workspace=workspace)["success"]
        result = store.ingest_document(root=str(root), workspace=workspace,
                                       title="notes", content="Original body " + workspace, metadata={})
        assert result["success"], result
        if inverted_order:
            from local_ai_hub.rag_workspaces import _original_document_source_id

            # Choose a pair ordered by path but reversed by source ID even
            # when the temporary workspace root differs across runs.
            root_sha = result["source_receipt"]["root_path_sha256"]
            names = [f"record-{i:02}" for i in range(32)]
            ids = [_original_document_source_id(root_sha, workspace, "doc:" + name) for name in names]
            index = next(i for i in range(len(ids) - 1) if ids[i] > ids[i + 1])
            for title in names[index:index + 2]:
                added = store.ingest_document(root=str(root), workspace=workspace, title=title,
                                              content="Original body " + workspace, metadata={})
                assert added["success"], added
        inventory = store.list_original_document_source_receipts(workspace, standalone_only=True)
        assert inventory["status"] == "verified", inventory
        entries.append({"workspace": workspace, "root": str(root), "source_store": store,
                        "source_receipts": inventory["receipts"]})
        for receipt in inventory["receipts"]:
            sources[(workspace, receipt["path"])] = "Original body " + workspace
    with closing(sqlite3.connect(store.db_path)) as con:
        con.execute("INSERT OR REPLACE INTO rag_meta VALUES(?,?)", ("embedding_reset_version", RESET_VERSION))
        con.commit()
    result = produce_nomic_shadow_final_index_set(
        config, workspace_entries=entries, owner=_Owner(), deadline=123.0,
        store_factory=lambda config, **kwargs: _CandidateSQLiteFixture(config, source=store))
    assert result["success"], result
    return config, result, roots, sources


def test_staged_multiple_receipts_in_path_order_verify_against_source_identity(tmp_path):
    config, result, roots, sources = _build_stage(tmp_path, inverted_order=True)
    report = verify_staged_nomic_shadow_coverage(config, staged_result=result,
                                                 workspace_roots=roots, source_snapshot=sources)
    assert report["coverage_verified"] is True
    assert report["standalone_candidate_coverage"]["candidate_count"] == 6
    assert report["activation_allowed"] is False


def test_staged_multiworkspace_verifies_without_writing(staged):
    config, result, roots, sources = staged
    assert result["identity"]["identity_sha256"] != result["identity"]["embedding_space_id"]
    stage = Path(result["index_path"])
    old = Path(config["server"]["state_dir"]) / "rag.sqlite3"
    before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in (old, stage)]
    report = verify_staged_nomic_shadow_coverage(config, staged_result=result,
                                                 workspace_roots=roots, source_snapshot=sources)
    assert report["coverage_verified"] is True
    assert report["workspaces"] == 2
    assert report["standalone_candidate_coverage"]["candidate_count"] == 2
    assert report["activation_allowed"] is False
    assert report["retrieval_quality_verified"] is False
    assert before == [hashlib.sha256(p.read_bytes()).hexdigest() for p in (old, stage)]


def test_staged_rejects_identity_config_and_incomplete_roster(staged):
    config, result, roots, sources = staged
    bad = {**result, "identity": {**result["identity"], "owner_session_id": "c" * 32}}
    with pytest.raises(ValueError):
        verify_staged_nomic_shadow_coverage(config, staged_result=bad, workspace_roots=roots, source_snapshot=sources)
    bad_terminal = {**result, "owner_terminal_receipt": {
        **result["owner_terminal_receipt"], "terminal_ns": 123456790}}
    with pytest.raises(ValueError):
        verify_staged_nomic_shadow_coverage(config, staged_result=bad_terminal,
                                            workspace_roots=roots, source_snapshot=sources)
    with pytest.raises(ValueError):
        verify_staged_nomic_shadow_coverage({**config, "rag": {"chunk_chars": 1234}},
                                            staged_result=result, workspace_roots=roots, source_snapshot=sources)
    with pytest.raises(ValueError):
        verify_staged_nomic_shadow_coverage(config, staged_result=result,
                                            workspace_roots=dict(list(roots.items())[:1]), source_snapshot=sources)
    wrong = {**sources, next(iter(sources)): "changed"}
    with pytest.raises(ValueError):
        verify_staged_nomic_shadow_coverage(config, staged_result=result, workspace_roots=roots, source_snapshot=wrong)


def test_staged_rejects_wrong_path_and_changed_project(staged):
    config, result, roots, sources = staged
    bad = {**result, "index_path": str(Path(result["index_path"]).parent.parent / "other.sqlite3")}
    with pytest.raises(ValueError):
        verify_staged_nomic_shadow_coverage(config, staged_result=bad, workspace_roots=roots, source_snapshot=sources)
    (Path(next(iter(roots.values()))) / "example.py").write_text("changed = True\n", encoding="utf-8")
    with pytest.raises(ValueError):
        verify_staged_nomic_shadow_coverage(config, staged_result=result, workspace_roots=roots, source_snapshot=sources)


def test_staged_rejects_extra_workspace_rows_even_with_updated_file_digest(staged):
    config, result, roots, sources = staged
    stage = Path(result["index_path"])
    with closing(sqlite3.connect(stage)) as con:
        con.execute("INSERT INTO project_file_owners(workspace,root,path) VALUES(?,?,?)",
                    ("foreign-workspace", "foreign-root", "extra.py"))
        con.commit()
    result = {**result, "artifact_binding": {**result["artifact_binding"],
               "artifact_sha256": hashlib.sha256(stage.read_bytes()).hexdigest()}}
    with pytest.raises(ValueError):
        verify_staged_nomic_shadow_coverage(config, staged_result=result, workspace_roots=roots, source_snapshot=sources)


def test_staged_rejects_rehashed_unrelated_standalone_chunk(staged):
    config, result, roots, sources = staged
    stage = Path(result["index_path"])
    with closing(sqlite3.connect(stage)) as con:
        con.execute("UPDATE chunks SET text=?,content_hash=? WHERE workspace=? AND path=?",
                    ("unrelated text", _fragment_hash("unrelated text"), "workspace-a", "doc:notes"))
        con.commit()
    result = {**result, "artifact_binding": {**result["artifact_binding"],
               "artifact_sha256": hashlib.sha256(stage.read_bytes()).hexdigest()}}
    with pytest.raises(ValueError):
        verify_staged_nomic_shadow_coverage(config, staged_result=result,
                                            workspace_roots=roots, source_snapshot=sources)
