import pytest

from local_ai_hub.services import LocalAIServices
from local_ai_hub.embeddings import EmbeddingModel


class _EmbeddingModel:
    def __init__(self) -> None:
        self.calls = []

    def encode(self, texts, *, query=False, priority=3):
        self.calls.append((list(texts), query, priority))
        return {
            "success": True,
            "backend": "sentence-transformers",
            "device": "cuda:0",
            "embeddings": [[0.25, 0.75]],
        }


class _Runtime:
    def __init__(self) -> None:
        self.requests = []

    def request(self, endpoint, payload):
        self.requests.append((endpoint, payload))
        return {"success": False, "error": "model not found in Ollama"}


class _Scheduler:
    def __init__(self) -> None:
        self.calls = []

    def submit(self, model, *, execute, **kwargs):
        self.calls.append((model, kwargs))
        return execute()


def _service(backend: str) -> tuple[LocalAIServices, _EmbeddingModel, _Runtime, _Scheduler]:
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {
        "models": {
            "embedding": "BAAI/bge-small-en-v1.5",
            "embedding_backend": backend,
        },
        "rag": {"embedding_batch_size": 12},
    }
    embeddings, runtime, scheduler = _EmbeddingModel(), _Runtime(), _Scheduler()
    service.embeddings = embeddings
    service.runtime = runtime
    service.scheduler = scheduler
    return service, embeddings, runtime, scheduler


@pytest.mark.parametrize(("backend", "model"), [
    ("auto", "BAAI/bge-small-en-v1.5"),
    ("ollama", "BAAI/bge-small-en-v1.5"),
    ("auto", "qwen3-embedding:0.6b"),
])
@pytest.mark.parametrize("query", [True, False])
def test_public_embedding_rejects_non_nomic_before_dispatch(backend, model, query):
    service, embeddings, runtime, scheduler = _service(backend)
    service.config["models"]["embedding"] = model
    result = service.embed(["indexed source"], priority=1, query=query)
    assert result["success"] is False
    assert result["error_code"] == "nomic_only_embedding_required"
    assert result["operation_not_started"] is True and result["request_not_sent"] is True
    assert result["fallback"] is False and result["production_authorized"] is False
    assert result["terminal"] is True and result["retryable"] is False
    assert embeddings.calls == runtime.requests == scheduler.calls == []


# The compatibility dispatcher remains independently testable with fake owners.
# Production admission is exercised above through the public embed method.
def test_owner_auto_embedding_backend_uses_accelerator_embedding_model() -> None:
    service, embeddings, runtime, scheduler = _service("auto")

    result = service._embed_with_owner(["indexed source"], priority=1)

    assert result["success"] is True
    assert result["device"] == "cuda:0"
    assert embeddings.calls == [(["indexed source"], False, 1)]
    assert runtime.requests == []
    assert scheduler.calls == []


def test_owner_explicit_ollama_embedding_backend_keeps_ollama_path() -> None:
    service, embeddings, runtime, scheduler = _service("ollama")

    result = service._embed_with_owner(["indexed source"], priority=1)

    assert result["success"] is False
    assert embeddings.calls == []
    assert len(runtime.requests) == 1
    assert len(scheduler.calls) == 1


def test_owner_ollama_embedding_preserves_scheduler_context() -> None:
    from local_ai_hub.model_policy import ModelExecutionPolicy

    for device in ("auto", "cpu"):
        service, _, runtime, _ = _service("ollama")
        service.config["models"]["embedding_device"] = device
        service._embed_with_owner(["indexed source"], priority=1)
        endpoint, payload = runtime.requests[0]
        assert endpoint == "/api/embed"
        assert payload["options"]["num_ctx"] == ModelExecutionPolicy(service.config).profile(
            service.config["models"]["embedding"]
        ).num_ctx
        assert (payload["options"].get("num_gpu") == 0) is (device == "cpu")


def test_owner_auto_ollama_tag_uses_scheduler_admission() -> None:
    service, embeddings, runtime, scheduler = _service("auto")
    service.config["models"].update({"embedding": "qwen3-embedding:0.6b", "embedding_device": "auto"})
    service._embed_with_owner(["indexed source"], priority=1)
    assert embeddings.calls == []
    assert runtime.requests[0][0] == "/api/embed"
    assert runtime.requests[0][1]["options"]["num_ctx"] > 0
    assert len(scheduler.calls) == 1


def test_auto_huggingface_model_skips_ollama_before_device_candidates(tmp_path, monkeypatch) -> None:
    model = EmbeddingModel({
        "server": {"state_dir": str(tmp_path)},
        "models": {
            "embedding": "BAAI/bge-small-en-v1.5",
            "embedding_backend": "auto",
            "embedding_device": "cpu",
            "allow_hf_downloads": False,
        },
        "features": {"rag": True},
        "cache": {"embeddings": False},
    })
    ollama_calls = []
    device_calls = []

    def ollama(texts):
        ollama_calls.append(list(texts))
        return None

    def encode_device(texts, *, query, priority):
        device_calls.append((list(texts), query, priority))
        return [[0.25, 0.75] for _ in texts], "sentence-transformers"

    monkeypatch.setattr(model, "_encode_ollama", ollama)
    monkeypatch.setattr(model, "_encode_st_batch", encode_device)

    result = model.encode(["HF-cached preprocessing input"], priority=1)

    assert result["success"] is True
    assert result["backend"] == "sentence-transformers"
    assert ollama_calls == []
    assert device_calls == [(["HF-cached preprocessing input"], False, 1)]
