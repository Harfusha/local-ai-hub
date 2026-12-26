import json

import pytest

from local_ai_hub import client as client_module


class Transport:
    def __init__(self):
        self.calls = []

    def open(self, method, path, body, headers, timeout, **kwargs):
        self.calls.append((method, timeout))
        return json.dumps({"success": True}).encode()


@pytest.mark.parametrize("method", ["get", "post"])
def test_short_and_expired_client_deadlines_do_not_expand(monkeypatch, method):
    monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {"server": {}})
    transport = Transport()
    client = client_module.HubClient(auto_start=False, inprocess_transport=transport)
    request = getattr(client, method)
    result = request("/api/test", timeout=0)
    assert result["request_not_sent"] and result["operation_not_started"]
    assert not result["outcome_unknown"] and not transport.calls
    assert request("/api/test", timeout=0.01)["success"]
    assert transport.calls == [(method.upper(), pytest.approx(0.01, abs=0.003))]


def test_zero_stream_and_wait_do_not_dispatch(monkeypatch):
    monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {"server": {}})
    monkeypatch.setattr(client_module, "urlopen", lambda *a, **k: pytest.fail("unexpected connection"))
    transport = Transport()
    client = client_module.HubClient(auto_start=False, inprocess_transport=transport)
    event, result = next(client.stream_events(timeout=0))
    assert event == "error" and result["request_not_sent"]
    assert client.wait_async_job("fixture", transport_timeout=0)["request_not_sent"]
    assert not transport.calls
