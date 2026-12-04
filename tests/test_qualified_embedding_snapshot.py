from __future__ import annotations

import time
from types import SimpleNamespace

from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
from local_ai_hub.services import ServiceRepositoryMixin


def test_openvino_embedding_cannot_return_success_after_request_deadline():
    def encode(*_args, **_kwargs):
        time.sleep(0.08)
        return {"success": True, "embeddings": [[1.0]]}

    service = object.__new__(ServiceRepositoryMixin)
    service.embeddings = SimpleNamespace(encode=encode)

    with deadline_scope(MonotonicDeadline(0.03)):
        result = service._encode_openvino_bounded(
            ["text"], model="embed", query=False, priority=3, wait_timeout=2.0,
        )

    assert result["success"] is False
    assert result["error_code"] == "embedding_warming"
    assert result["timed_out"] is True
    assert result["outcome_unknown"] is True
    assert "embeddings" not in result
