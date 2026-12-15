from types import SimpleNamespace

from local_ai_hub.reranker import Reranker


def test_reranker_reads_revision_from_actual_loaded_snapshot_path(tmp_path):
    revision = "7bdcdf89c776fadc557b189c42b754d89d7832d1"
    snapshot = tmp_path / "models--fixture" / "snapshots" / revision
    snapshot.mkdir(parents=True)
    reranker = object.__new__(Reranker)
    reranker._model = SimpleNamespace(config=SimpleNamespace(
        _commit_hash=None, _name_or_path="Harfusha/local-ai-hub-bge-reranker-v2-m3-code",
    ))
    reranker._snapshot_path = None
    reranker._loaded_model_path = str(snapshot)

    assert reranker._loaded_model_revision() == revision


def test_reranker_does_not_infer_revision_from_unrelated_path(tmp_path):
    reranker = object.__new__(Reranker)
    reranker._model = SimpleNamespace(config=SimpleNamespace(
        _commit_hash=None, _name_or_path=str(tmp_path / "models" / "not-a-revision"),
    ))
    reranker._snapshot_path = None
    reranker._loaded_model_path = None

    assert reranker._loaded_model_revision() is None
