import pytest

from tests.test_model_fallback_scope import _service


@pytest.mark.parametrize("not_sent", [False, True])
def test_provider_exception_requires_unsent_evidence_before_fallback(not_sent):
    service, calls = _service("main", "fallback", fail_requested=False)

    class ProviderError(RuntimeError):
        request_not_sent = not_sent

    def request(_endpoint, payload, _on_chunk, **kwargs):
        model = payload["model"]
        calls.append(model)
        if model == "main":
            raise ProviderError("connection reset")
        return {"response": "Done.", "done": True}

    service.runtime.request_stream = request
    result = service._generate("main", "Inspect source.", "", 64, 0.0,
                               source="review", priority=1, use_cache=False)
    if not_sent:
        assert result["success"] and calls == ["main", "fallback"]
    else:
        assert result["outcome_unknown"] and result["cleanup_unconfirmed"]
        assert not result["retryable"] and calls == ["main"]
