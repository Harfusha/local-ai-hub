from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from local_ai_hub.embeddings import EmbeddingModel


@pytest.mark.parametrize(
    ("priority", "foreground", "limit", "expected"),
    [(1, 3, None, 0.0), (2, 3, None, 0.0), (2, 2, 0.25, 0.25),
     (3, 3, 0.5, 0.5), (3, 4, 0.5, 0.0)],
)
def test_gpu_gate_respects_configured_foreground(priority, foreground, limit, expected, monkeypatch):
    waits = []

    @contextmanager
    def slot(_priority, *, timeout):
        waits.append(timeout)
        yield

    monkeypatch.setattr("local_ai_hub.embeddings.auxiliary_timeout", lambda value: value)
    model = EmbeddingModel.__new__(EmbeddingModel)
    model.device = "auto"
    model._embedding_gpu_gate = SimpleNamespace(slot=slot, foreground_priority=foreground)
    model._encode_owned_impl = lambda *_args: {"success": True}
    assert model._encode_gpu_admitted(["text"], False, priority, limit)["success"]
    assert waits == [expected]
