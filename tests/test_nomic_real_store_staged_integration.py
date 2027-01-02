"""Disposable integration of the real Nomic candidate store and staged verifier."""

from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3

from local_ai_hub.nomic_shadow_producer import (
    _CandidateRAGStore,
    produce_nomic_shadow_final_index_set,
)
from tests.test_audit_round3_rag import FixtureEmbeddings, FixtureStore
from tests.test_nomic_staged_shadow_coverage import _Owner
from tools.embedding_reset import RESET_VERSION
from tools.nomic_staged_shadow_coverage import verify_staged_nomic_shadow_coverage


class _DeterministicOwner(_Owner):
    """Match the managed owner's receipt echo and normalized 256D envelope."""

    def document_token_count(self, text, *, route):
        assert self._receipt is not None
        assert route["operation"] == "document"
        assert route["model"] == self._receipt["model"]
        assert route["model_digest"] == self._receipt["model_digest"]
        assert route["device"] == "cpu"
        return len(text.split()) + 2

    def embed(self, texts, *, query, deadline, should_stop):
        assert self._receipt is not None
        assert query is False and deadline == self._session_deadline
        assert should_stop is self._session_should_stop
        return {**self._receipt, "success": True,
                "embeddings": [[1.0] + [0.0] * 255 for _ in texts],
                "embedding_backend": "llama_cpp", "embedding_device": "cpu"}


def test_real_candidate_store_multiworkspace_staged_verification(tmp_path):
    config = {"server": {"state_dir": str(tmp_path / "state")}, "models": {}, "rag": {}}
    source = FixtureStore(config, FixtureEmbeddings())
    entries, roots, sources = [], {}, {}
    for workspace in ("workspace-a", "workspace-b"):
        root = tmp_path / workspace
        root.mkdir()
        (root / "example.py").write_text("def example():\n    return 42\n", encoding="utf-8")
        roots[workspace] = str(root)
        indexed = source.index(str(root), workspace=workspace)
        assert indexed["success"], indexed
        body = "Original body " + workspace
        ingested = source.ingest_document(root=str(root), workspace=workspace,
                                          title="notes", content=body, metadata={})
        assert ingested["success"], ingested
        inventory = source.list_original_document_source_receipts(workspace, standalone_only=True)
        assert inventory["status"] == "verified", inventory
        entries.append({"workspace": workspace, "root": str(root), "source_store": source,
                        "source_receipts": inventory["receipts"]})
        for receipt in inventory["receipts"]:
            sources[(workspace, receipt["path"])] = body
    with closing(sqlite3.connect(source.db_path)) as con:
        con.execute("INSERT OR REPLACE INTO rag_meta VALUES(?,?)",
                    ("embedding_reset_version", RESET_VERSION))
        con.commit()
    before = hashlib.sha256(Path(source.db_path).read_bytes()).hexdigest()
    owner = _DeterministicOwner()
    result = produce_nomic_shadow_final_index_set(
        config, workspace_entries=entries, owner=owner, deadline=123.0,
        store_factory=_CandidateRAGStore,
    )
    assert result["success"], result
    assert result["owner_receipt_verified"] is True
    assert result["activation_allowed"] is False
    stage = Path(result["index_path"])
    staged_before = hashlib.sha256(stage.read_bytes()).hexdigest()
    report = verify_staged_nomic_shadow_coverage(
        config, staged_result=result, workspace_roots=roots, source_snapshot=sources,
    )
    assert report["coverage_verified"] is True
    assert report["workspaces"] == 2
    assert report["standalone_candidate_coverage"]["candidate_count"] == 2
    assert report["activation_allowed"] is False
    assert hashlib.sha256(stage.read_bytes()).hexdigest() == staged_before
    assert hashlib.sha256(Path(source.db_path).read_bytes()).hexdigest() == before
