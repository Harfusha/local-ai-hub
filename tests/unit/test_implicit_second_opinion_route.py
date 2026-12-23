import pytest

from local_ai_hub.router import ModelRouter
from local_ai_hub.service_delegation import ServiceDelegationMixin


@pytest.mark.parametrize(("override", "fallback"), [("", True), ("configured-reasoner", False)])
def test_second_opinion_only_pins_explicit_model(override, fallback):
    service = ServiceDelegationMixin()
    service.config = {"models": {"reasoning": "configured-reasoner"}}
    service.router = ModelRouter(service.config)
    service._resolve_local_task_project = lambda root: (None, None, None, None)
    service._request_laya_model_route = lambda *args, **kwargs: None
    calls = []

    def generate(model, prompt, context, max_tokens, temperature, **kwargs):
        calls.append((model, kwargs))
        return {"success": True, "model": model, "text": "advisory"}

    service._generate = generate
    result = service.second_opinion({"question": "Check the candidate", "model": override})
    assert result["success"] is True
    assert len(calls) == 1
    assert calls[0][0] == "configured-reasoner"
    assert calls[0][1]["allow_model_fallback"] is fallback
