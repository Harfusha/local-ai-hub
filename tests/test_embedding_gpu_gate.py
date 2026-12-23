import threading
from contextlib import nullcontext

import pytest

from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.priority_gate import CooperativePriorityGate


def test_gpu_gate_serializes_owned_embedding_and_preserves_execution_timeout():
    model = EmbeddingModel.__new__(EmbeddingModel)
    model.backend = "test"
    model.device = "cuda"
    model._embedding_gpu_gate = CooperativePriorityGate()
    entered, release = threading.Event(), threading.Event()
    calls = []

    def execute(texts, *_args):
        calls.append(texts[0])
        if texts[0] == "first":
            entered.set()
            assert release.wait(5)
        if texts[0] == "timeout":
            raise TimeoutError("physical execution timed out")
        return {"success": True}

    model._encode_owned_impl = execute
    first = threading.Thread(target=model._encode_owned, args=(["first"],))
    second = threading.Thread(target=model._encode_owned, args=(["second"],))
    first.start()
    assert entered.wait(5)
    second.start()
    assert calls == ["first"]
    release.set()
    first.join(5)
    second.join(5)
    assert calls == ["first", "second"]
    with pytest.raises(TimeoutError, match="physical execution"):
        model._encode_owned(["timeout"])


def test_gpu_gate_admission_timeout_respects_caller_deadline():
    model = EmbeddingModel.__new__(EmbeddingModel)
    model.device = "cuda"
    model._encode_owned_impl = lambda *_args: {"success": True}

    class RecordingGate:
        timeout = None

        def slot(self, _priority, *, timeout):
            self.timeout = timeout
            return nullcontext()

    model._embedding_gpu_gate = RecordingGate()
    result = model._encode_gpu_admitted(["query"], True, 3, 0.05)

    assert result["success"] is True
    assert model._embedding_gpu_gate.timeout == pytest.approx(0.05)
