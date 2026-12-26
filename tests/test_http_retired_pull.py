import http.client
import json
from unittest.mock import Mock
from urllib.parse import urlsplit

from local_ai_hub import http_server
from tests.test_http_route_operation_acceptance import running_http_hub


def test_retired_pull_over_http_never_contacts_provider(running_http_hub, monkeypatch):
    base_url, _ = running_http_hub
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    provider = Mock(side_effect=AssertionError("provider must not be contacted"))
    monkeypatch.setattr(http_server.urllib.request, "urlopen", provider)
    address = urlsplit(base_url)
    connection = http.client.HTTPConnection(address.hostname, address.port, timeout=15)
    try:
        connection.request("POST", "/api/models/manage", body=json.dumps({
            "action": "pull", "model": "qwen2.5-coder:3b",
        }), headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        result = json.load(response)
    finally:
        connection.close()
    assert response.status == 409
    assert result["error_code"] == "model_retired_on_host"
    assert result["operation_not_started"] and result["terminal"] and not result["retryable"]
    provider.assert_not_called()
