"""Offline RAG integration checks using disposable repositories and fake embeddings."""
from pathlib import Path
import sys

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from local_ai_hub.rag import RAGStore


class FixtureEmbeddings:
    space_id = "audit-fixture-space"

    def embed(self, texts, *args, **kwargs):
        return {
            "success": True,
            "model": "fixture-embed",
            "backend": "fixture",
            "device": "cpu",
            "model_digest": "a" * 64,
            "embedding_space_id": self.space_id,
            "embeddings": [[0.1, 0.2] for _ in texts],
        }


class FixtureStore(RAGStore):
    def _embedding_retrieval_route(self, operation, *, language=None):
        return {
            "operation": operation,
            "language": language,
            "model": "fixture-embed",
            "backend": "fixture",
            "device": "cpu",
            "model_digest": "a" * 64,
        }


@pytest.fixture
def fixture_store(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    store = FixtureStore(
        {"server": {"state_dir": str(tmp_path / "state")}, "rag": {}},
        FixtureEmbeddings(),
    )
    return root, store


def test_index_search_and_update_offline(fixture_store):
    root, store = fixture_store
    source = root / "guide.py"
    source.write_text("def copperfalcon():\n    return 'copperfalcon'\n", encoding="utf-8")
    indexed = store.index(str(root), workspace="audit")
    assert indexed["success"], indexed
    found = store.search("copperfalcon", workspace="audit", lexical_only=True, use_reranker=False)
    assert found["success"], found
    assert "guide.py" in str(found)

    source.write_text("def silversparrow():\n    return 'silversparrow'\n", encoding="utf-8")
    updated = store.index(str(root), workspace="audit")
    assert updated["success"], updated
    found = store.search("silversparrow", workspace="audit", lexical_only=True, use_reranker=False)
    assert found["success"], found
    assert "guide.py" in str(found)


def test_missing_root_does_not_publish(fixture_store):
    root, store = fixture_store
    result = store.index(str(root / "absent"), workspace="missing")
    assert result["success"] is False
    assert not store.has_workspace_chunks(workspace="missing")


def test_invalid_document_language_rejected(fixture_store):
    root, store = fixture_store
    result = store.index(str(root), workspace="invalid", document_languages={"guide.py": "invalid language!"})
    assert result["success"] is False
    assert result["error_code"] == "invalid_document_language"
    assert result["terminal"] is True


def test_removed_file_is_pruned_from_search(fixture_store):
    root, store = fixture_store
    source = root / "obsolete.py"
    source.write_text("def amberotter():\n    return 'amberotter'\n", encoding="utf-8")
    indexed = store.index(str(root), workspace="prune")
    assert indexed["success"], indexed
    source.unlink()
    updated = store.index(str(root), workspace="prune")
    assert updated["success"], updated
    found = store.search("amberotter", workspace="prune", lexical_only=True, use_reranker=False)
    assert found["success"], found
    assert "obsolete.py" not in str(found)


def test_semantic_search_uses_fixture_embeddings(fixture_store):
    root, store = fixture_store
    (root / "flight.py").write_text("def copperfalcon():\n    return 'flight'\n", encoding="utf-8")
    indexed = store.index(str(root), workspace="semantic")
    assert indexed["success"], indexed
    found = store.search("copperfalcon", workspace="semantic", semantic_only=True, use_reranker=False)
    assert found["success"], found
    assert "flight.py" in str(found)


def test_workspace_search_isolation(fixture_store, tmp_path):
    root, store = fixture_store
    other = tmp_path / "other"
    other.mkdir()
    (root / "first.py").write_text("def copperfalcon():\n    pass\n", encoding="utf-8")
    (other / "second.py").write_text("def silversparrow():\n    pass\n", encoding="utf-8")
    assert store.index(str(root), workspace="first")["success"]
    assert store.index(str(other), workspace="second")["success"]
    found = store.search("silversparrow", workspace="first", lexical_only=True, use_reranker=False)
    assert found["success"], found
    assert "second.py" not in str(found)
