from types import SimpleNamespace
import sys

from local_ai_hub.reranker import Reranker


def test_cached_snapshot_never_fetches_missing_files(tmp_path, monkeypatch):
    snapshot = tmp_path / "hub" / "models--example--ranker" / "snapshots" / ("a" * 40)
    snapshot.mkdir(parents=True)
    (snapshot / "config.json").write_text("{}")
    (snapshot / "model.safetensors").write_bytes(b"fixture")
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    calls = []

    def encoder(name, **kwargs):
        calls.append((name, kwargs))
        if name == "example/ranker":
            raise OSError("not available through the first cache")
        return object()

    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(CrossEncoder=encoder))
    monkeypatch.setattr("local_ai_hub.reranker.load_model", lambda instance, **kw: kw["factory"]())
    ranker = Reranker({"models": {"reranker": "example/ranker", "reranker_backend": "torch", "reranker_device": "cpu"}, "features": {"reranker": True}})
    monkeypatch.setattr(ranker, "_candidate_specs", lambda: [("torch", "cpu")])
    monkeypatch.setattr(ranker, "_runtime_fingerprint", lambda *_: "fixture")
    assert ranker._load_candidate(0), ranker._load_error
    assert len(calls) == 2
    assert calls[1][0] == str(snapshot)
    assert all(kwargs["local_files_only"] is True for _, kwargs in calls)
    assert ranker._loaded_model_path == str(snapshot)
    assert ranker._loaded_model_revision() == "a" * 40
