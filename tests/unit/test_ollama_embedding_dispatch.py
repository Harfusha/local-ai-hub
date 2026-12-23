from io import BytesIO
from types import SimpleNamespace
import json

import pytest

from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.service_repository import ServiceRepositoryMixin


@pytest.mark.parametrize("installed", [False, True])
@pytest.mark.parametrize("changed", [False, True])
def test_ollama_embedding_dispatch_validates_once(monkeypatch, tmp_path, installed, changed):
    from local_ai_hub import auxiliary_execution, ollama

    config = {
        "server": {"state_dir": str(tmp_path), "ollama_url": "http://fixture"},
        "ollama": {"enabled": True},
        "models": {"embedding": "fixture", "embedding_backend": "ollama", "embedding_device": "cpu"},
        "cache": {"embeddings": False},
    }
    if installed:
        config["_execution_manifest"] = {}
    runtime = OllamaRuntime(config)
    monkeypatch.setattr(runtime, "model_digest", lambda model, **kwargs: ("b" if changed and requests else "a") * 64)
    monkeypatch.setattr(runtime, "version", lambda: "fixture-version")
    requests = []
    validations = []
    original = auxiliary_execution.admit_auxiliary

    def validate(*args, **kwargs):
        validations.append(kwargs["payload"])
        return original(*args, **kwargs)

    def open_request(request, **kwargs):
        requests.append(json.loads(request.data))
        return BytesIO(b'{"embeddings":[[0.5,0.5]]}')

    monkeypatch.setattr(auxiliary_execution, "admit_auxiliary", validate)
    def open_interruptible(request, deadline, should_stop, *, on_dispatch):
        on_dispatch()
        return open_request(request)

    monkeypatch.setattr(ollama, "urlopen", open_request)
    monkeypatch.setattr(ollama, "_open_interruptible_response", open_interruptible)
    service = object.__new__(ServiceRepositoryMixin)
    service.config = config
    service.runtime = runtime
    service.scheduler = SimpleNamespace(submit=lambda *args, **kwargs: kwargs["execute"]())
    result = service.embed(["hello"], query=True)
    if changed:
        assert result["success"] is False
        assert result["error_code"] == "embedding_identity_changed"
        assert "embeddings" not in result
    else:
        assert result["success"], result
        assert result["embeddings"] == [[0.5, 0.5]]
        assert result["model_digest"] == "a" * 64
        assert result["device"] == "cpu"
    assert len(validations) == len(requests) == 1
    assert validations[0] == requests[0]
    assert requests[0]["truncate"] is False
    assert requests[0]["options"] == {"num_ctx": 16384, "num_gpu": 0}


def test_ollama_space_uses_result_not_unrelated_local_encoder(tmp_path):
    from local_ai_hub.rag_index import RAGIndexMixin

    index = object.__new__(RAGIndexMixin)
    index.config = {"models": {}}
    index.services = SimpleNamespace(embeddings=SimpleNamespace(embedding_space_id=lambda: "local-space"))
    result = {"backend": "ollama", "model": "fixture", "device": "cpu", "model_digest": "a" * 64}
    original = index._embedding_space_id(result)
    changed = index._embedding_space_id({**result, "model_digest": "b" * 64})
    assert original != changed
    assert original != "local-space"


def test_ollama_vectors_index_and_search_with_observed_identity(monkeypatch, tmp_path):
    from local_ai_hub import ollama
    from local_ai_hub.rag import RAGStore

    root = tmp_path / "project"
    root.mkdir()
    (root / "example.py").write_text("def example():\n    return 42\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "ollama_url": "http://fixture"},
        "ollama": {"enabled": True},
        "models": {"embedding": "fixture", "embedding_backend": "ollama", "embedding_device": "cpu"},
        "cache": {"embeddings": False},
        "rag": {"extensions": [".py"], "ignore_dirs": [], "chunk_chars": 4096, "chunk_overlap_chars": 0},
        "cpu_retrieval": {}, "workspace_cache": {},
    }
    digest = ["a" * 64]
    dimension = [2]
    runtime = OllamaRuntime(config)
    monkeypatch.setattr(runtime, "model_digest", lambda model, **kwargs: digest[0])
    monkeypatch.setattr(runtime, "version", lambda: "fixture-version")

    def open_request(request, **kwargs):
        payload = json.loads(request.data)
        return BytesIO(json.dumps({"embeddings": [[1.0] * dimension[0] for _ in payload["input"]]}).encode())

    def open_interruptible(request, deadline, should_stop, *, on_dispatch):
        on_dispatch()
        return open_request(request)

    monkeypatch.setattr(ollama, "urlopen", open_request)
    monkeypatch.setattr(ollama, "_open_interruptible_response", open_interruptible)
    service = object.__new__(ServiceRepositoryMixin)
    service.config, service.runtime = config, runtime
    service.scheduler = SimpleNamespace(submit=lambda *args, **kwargs: kwargs["execute"]())
    service.embeddings = SimpleNamespace(embedding_space_id=lambda: "unrelated-local-space")
    store = RAGStore(config, service, SimpleNamespace())
    indexed = store.index(str(root))
    assert indexed["success"], indexed
    found = store.search("example", workspace=indexed["workspace"], use_reranker=False, semantic_only=True)
    assert found["results"], found
    digest[0] = "b" * 64
    changed = store.search("example", workspace=indexed["workspace"], use_reranker=False, semantic_only=True)
    assert not changed["results"], changed
    digest[0] = "a" * 64
    dimension[0] = 3
    resized = store.search("another query", workspace=indexed["workspace"], use_reranker=False, semantic_only=True)
    assert not resized["results"], resized


@pytest.mark.parametrize("requested, expected", [
    ("fixture", True), ("fixture:latest", True), ("fixture:other", False),
    ("registry.example:5000/team/fixture", True),
    ("registry.example:5000/team/fixture:other", False),
])
def test_ollama_digest_resolves_only_implicit_latest(requested, expected):
    runtime = object.__new__(OllamaRuntime)
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.config = {"ollama": {"enabled": True}}
    runtime.request = lambda *args, **kwargs: {"models": [
        {"name": "fixture:latest", "digest": "a" * 64},
        {"name": "registry.example:5000/team/fixture:latest", "digest": "a" * 64},
    ]}
    assert (runtime.model_digest(requested, force_refresh=True) == "a" * 64) is expected
    assert (runtime.model_digest(requested) == "a" * 64) is expected


@pytest.mark.parametrize("response", [
    None,
    {"_lah_embedding_model_digest": "a" * 64},
    {"_lah_embedding_model_digest": "a" * 64, "embeddings": []},
    {"_lah_embedding_model_digest": "a" * 64, "embeddings": [[True, 1.0]]},
    {"_lah_embedding_model_digest": "a" * 64, "embeddings": [[float("nan"), 1.0]]},
    {"_lah_embedding_model_digest": "a" * 64, "embeddings": [[1.0], [1.0]]},
])
def test_invalid_ollama_vectors_never_report_success(tmp_path, response):
    calls = []
    service = object.__new__(ServiceRepositoryMixin)
    service.config = {
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "fixture", "embedding_backend": "ollama"},
    }

    def request(*args, **kwargs):
        calls.append(args)
        return response

    service.runtime = SimpleNamespace(request=request, model_digest=lambda *_a, **_k: "a" * 64)
    service.scheduler = SimpleNamespace(submit=lambda *args, **kwargs: kwargs["execute"]())
    result = service.embed(["hello"])
    assert result["success"] is False
    assert result["error_code"] in {"invalid_embedding_response", "invalid_embedding_vectors"}
    assert "embeddings" not in result
    assert len(calls) == 1


def test_ollama_dimension_must_remain_stable_across_batches(tmp_path):
    service = object.__new__(ServiceRepositoryMixin)
    service.config = {
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "fixture", "embedding_backend": "ollama"},
        "rag": {"embedding_batch_size": 1},
    }
    calls = []

    def request(endpoint, payload):
        calls.append(payload)
        return {"_lah_embedding_model_digest": "a" * 64, "embeddings": [[1.0] * len(calls)]}

    service.runtime = SimpleNamespace(request=request, model_digest=lambda *_a, **_k: "a" * 64)
    service.scheduler = SimpleNamespace(submit=lambda *args, **kwargs: kwargs["execute"]())
    result = service.embed(["first", "second"])
    assert result["error_code"] == "invalid_embedding_vectors"
    assert "embeddings" not in result
    assert len(calls) == 2


def test_ollama_embedding_propagates_parent_cancellation_without_deadline(tmp_path):
    import threading
    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT

    parent = threading.Event()
    calls = []
    service = object.__new__(ServiceRepositoryMixin)
    service.config = {
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "fixture", "embedding_backend": "ollama"},
    }

    def request(endpoint, payload, *, should_stop):
        calls.append(endpoint)
        assert not should_stop()
        parent.set()
        assert should_stop()
        return {"success": False, "cancelled": True}

    service.runtime = SimpleNamespace(request=request)
    service.scheduler = SimpleNamespace(submit=lambda *args, **kwargs: kwargs["execute"]())
    token = CURRENT_REQUEST_CANCEL_EVENT.set(parent)
    try:
        result = service.embed(["hello"])
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    assert result["success"] is False
    assert result["cancelled"] is True
    assert calls == ["/api/embed"]
