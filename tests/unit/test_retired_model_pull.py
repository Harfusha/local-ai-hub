from types import SimpleNamespace
from unittest.mock import Mock

from local_ai_hub import http_server


def test_retired_pull_never_reaches_provider(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={"server": {"ollama_url": "http://localhost"}}))
    provider = Mock(side_effect=AssertionError("provider must not be contacted"))
    monkeypatch.setattr(http_server.urllib.request, "urlopen", provider)

    handler = object.__new__(http_server.Handler)
    result = handler._handle_models_action("pull", "registry.ollama.ai/library/qwen2.5-coder:3b")

    assert result["error_code"] == "model_retired_on_host"
    assert result["operation_not_started"] and result["terminal"] and not result["retryable"]
    provider.assert_not_called()
