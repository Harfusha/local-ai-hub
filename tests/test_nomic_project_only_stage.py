from contextlib import closing
import hashlib
import sqlite3

from local_ai_hub.nomic_shadow_producer import produce_nomic_shadow_final_index_set
from local_ai_hub.rag_workspaces import _write_original_document_source
from tests.test_audit_round3_rag import FixtureEmbeddings, FixtureStore
from tests.test_nomic_staged_shadow_coverage import _CandidateSQLiteFixture, _Owner
from tools.embedding_reset import RESET_VERSION
from tools.nomic_staged_shadow_coverage import verify_staged_nomic_shadow_coverage


def _project_store(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "example.py").write_text("def example():\n    return 42\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}, "models": {}, "rag": {}}
    store = FixtureStore(config, FixtureEmbeddings())
    assert store.index(str(root), workspace="project-only")["success"]
    with closing(sqlite3.connect(store.db_path)) as con:
        assert con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rag_original_sources'"
        ).fetchone() is None
        assert con.execute("SELECT COUNT(*) FROM rag_documents WHERE workspace=?",
                           ("project-only",)).fetchone()[0] == 0
        con.execute("INSERT OR REPLACE INTO rag_meta VALUES(?,?)",
                    ("embedding_reset_version", RESET_VERSION))
        con.commit()
    return config, store, root


def test_missing_original_schema_is_unknown(tmp_path):
    _, store, _ = _project_store(tmp_path)
    inventory = store.list_original_document_source_receipts("project-only", standalone_only=True)
    assert inventory == {"status": "unknown", "count": None, "receipts": None,
                         "reason": "original_source_inventory_schema_unavailable"}


class _LazyCandidate(_CandidateSQLiteFixture):
    def __init__(self, config, *, source):
        super().__init__(config, source=source)
        with closing(sqlite3.connect(self.db_path)) as con:
            con.execute("DROP TRIGGER IF EXISTS rag_original_sources_delete_document")
            con.execute("DROP TABLE IF EXISTS rag_original_sources")
            con.commit()


def test_project_only_stage_verifies_empty_standalone_inventory(tmp_path):
    config, store, root = _project_store(tmp_path)
    # Establish the canonical schema through its writer, then remove only
    # this synthetic source. Missing schema alone cannot prove an empty set.
    with closing(sqlite3.connect(store.db_path)) as con:
        _write_original_document_source(
            con, root_path_sha256="a" * 64, workspace="project-only", path="doc:fixture",
            raw_content="fixture", indexed_input="fixture", title="fixture", metadata_json="{}")
        con.execute("DELETE FROM rag_original_sources WHERE workspace=? AND path=?",
                    ("project-only", "doc:fixture"))
        con.commit()
    inventory = store.list_original_document_source_receipts("project-only", standalone_only=True)
    assert inventory["status"] == "verified", inventory
    assert inventory["count"] == 0
    assert inventory["receipts"] == []
    legacy_before = hashlib.sha256(store.db_path.read_bytes()).hexdigest()
    result = produce_nomic_shadow_final_index_set(
        config, workspace_entries=[{"workspace": "project-only", "root": str(root),
                                    "source_store": store, "source_receipts": inventory["receipts"]}],
        owner=_Owner(), deadline=123.0,
        store_factory=lambda config, **kwargs: _LazyCandidate(config, source=store))
    assert result["success"], result
    report = verify_staged_nomic_shadow_coverage(
        config, staged_result=result, workspace_roots={"project-only": str(root)}, source_snapshot={})
    assert report["coverage_verified"] is True
    assert report["standalone_candidate_coverage"] == {
        "status": "verified_zero", "source_count": 0, "candidate_count": 0}
    schema = """SELECT name,sql FROM sqlite_master
                WHERE name IN ('rag_original_sources','rag_original_sources_delete_document')
                ORDER BY name"""
    with closing(sqlite3.connect(store.db_path)) as old, closing(
            sqlite3.connect(result["index_path"])) as candidate:
        expected = old.execute(schema).fetchall()
        assert len(expected) == 2
        assert candidate.execute(schema).fetchall() == expected
        assert candidate.execute("SELECT COUNT(*) FROM rag_original_sources").fetchone() == (0,)
    assert report["activation_allowed"] is False
    assert hashlib.sha256(store.db_path.read_bytes()).hexdigest() == legacy_before
