from contextlib import contextmanager
from types import SimpleNamespace

from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.rag_outcomes import unconfirmed_embedding_result


def test_busy_gpu_gate_is_retryable_without_dispatch():
    @contextmanager
    def busy(*_args, **_kwargs):
        raise TimeoutError
        yield

    model = EmbeddingModel.__new__(EmbeddingModel)
    model.device = "auto"
    model._embedding_gpu_gate = SimpleNamespace(slot=busy, foreground_priority=3)
    model._encode_owned_impl = lambda *_args: (_ for _ in ()).throw(AssertionError("unexpected dispatch"))
    result = model._encode_gpu_admitted(["text"], False, 0, None)
    assert result["gpu_admission_reason"] == "gpu_gate_busy"
    assert result["operation_not_started"] and result["retryable"]
    assert unconfirmed_embedding_result(result) is None
