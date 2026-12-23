from unittest.mock import MagicMock

import pytest

from local_ai_hub.services import LocalAIServices


def make_service():
    service = object.__new__(LocalAIServices)
    service.config = {"models": {"fast_code": "default"}}
    service.router = MagicMock()
    service.router.model_for_role.return_value = "default"
    service._generate = MagicMock(return_value={"success": True, "text": "pass"})
    service._request_laya_model_route = MagicMock()
    return service


def test_explicit_draft_model_is_used_without_silent_fallback():
    service = make_service()
    result = service.speculative_draft({"task": "Make a function", "model": "chosen", "root": "."})
    assert result["success"] is True
    args, kwargs = service._generate.call_args
    assert args[0] == "chosen"
    assert kwargs["allow_model_fallback"] is False
    assert kwargs["route"]["model_override"] is True
    service._request_laya_model_route.assert_not_called()


@pytest.mark.parametrize("model", [" spaced", "bad\x00name", 12])
def test_invalid_draft_model_does_not_dispatch(model):
    service = make_service()
    result = service.speculative_draft({"task": "Make a function", "model": model})
    assert result["error_code"] == "invalid_model"
    service._generate.assert_not_called()
