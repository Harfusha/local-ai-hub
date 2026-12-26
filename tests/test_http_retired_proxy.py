"""Verify retired model rejection at the real HTTP proxy boundary."""

import json
from urllib import request
from urllib.error import HTTPError
from unittest.mock import Mock

from tests.test_http_route_operation_acceptance import running_http_hub


def test_http_proxy_rejects_retired_model_before_provider(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    provider = Mock(spec=["request", "request_interruptible", "generate", "chat", "prepare_model"])
    monkeypatch.setattr(app.services, "runtime", provider)
    payload = {"model": "qwen2.5-coder:3b", "messages": [{"role": "user", "content": "test"}]}
    req = request.Request(base_url + "/api/chat", data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
    try:
        response = request.urlopen(req, timeout=15)
    except HTTPError as exc:
        response = exc
    with response:
        result = json.load(response)
    assert result["error_code"] == "model_retired_on_host"
    assert result["request_not_sent"] and result["terminal"] and not result["retryable"]
    assert not provider.mock_calls
