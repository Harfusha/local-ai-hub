"""Model lifecycle dispatch with synthetic HTTP clients only."""

from types import SimpleNamespace

import pytest

from tools.desktop_dispatch_models import dispatch_models


class Client:
    def __init__(self, response=None, error=None, online=True):
        self.response = response
        self.error = error
        self.online = online
        self.calls = []
        self.closed = False

    def _online(self, timeout):
        return self.online

    def post(self, route, payload, **kwargs):
        self.calls.append((route, payload, kwargs))
        if self.error:
            raise self.error
        return self.response

    def close(self):
        self.closed = True


def dispatch(action, client):
    bridge = SimpleNamespace(text_field=lambda args, key, limit: args[key])
    control = SimpleNamespace(
        _client=lambda: client,
        read=lambda name: (
            {"config": {"ollama": {"enabled": True}}}
            if name == "Settings"
            else {"running_status_available": True, "models": [{"name": "fixture:1", "running": False}]}
        ),
    )
    return dispatch_models(bridge, control, "model_manage", {
        "confirmed": True, "action": action, "model": "fixture:1",
    })


@pytest.mark.parametrize("action,receipt", [("pull", "pulled"), ("delete", "deleted")])
def test_exact_receipt_and_provider_route(action, receipt):
    client = Client({"success": True, receipt: "fixture:1"})
    assert dispatch(action, client)["success"] is True
    assert client.calls == [("/api/models/manage", {"action": action, "model": "fixture:1"},
                             {"timeout": 630.0 if action == "pull" else 30.0})]
    assert client.closed


@pytest.mark.parametrize("action", ["pull", "delete"])
@pytest.mark.parametrize("response,error", [
    (None, TimeoutError("timeout")),
    ("invalid", None),
    ({"success": True, "pulled": "other", "deleted": "other"}, None),
    ({"success": False, "outcome_unknown": True}, None),
    ({"success": True, "in_progress": True}, None),
])
def test_unconfirmed_mutation_is_unknown_and_never_replayed(action, response, error):
    client = Client(response, error)
    result = dispatch(action, client)
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert len(client.calls) == 1
    assert client.closed


def test_offline_and_explicit_rejection_preserve_evidence():
    offline = Client(online=False)
    assert dispatch("pull", offline)["request_not_sent"] is True
    assert not offline.calls and offline.closed
    rejected = Client({"success": False, "error_code": "provider_rejected", "terminal": True})
    assert dispatch("pull", rejected)["error_code"] == "provider_rejected"
    assert len(rejected.calls) == 1 and rejected.closed
