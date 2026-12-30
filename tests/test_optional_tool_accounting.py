from types import SimpleNamespace

from local_ai_hub import http_server
from local_ai_hub.http_admin import HTTPAdminMixin


def test_tool_accounting_does_not_claim_mutation_journal(monkeypatch):
    recorded = []

    def forbidden_claim(*args):
        raise AssertionError("telemetry must not claim the recovery journal")

    app = SimpleNamespace(telemetry=SimpleNamespace(record_tool_accounting=lambda event: recorded.append(event) or True),
                          recovery=object(), endpoint_stats=None)
    monkeypatch.setattr(http_server, "APP", app)
    responses = []
    handler = SimpleNamespace(_claim_recovery=forbidden_claim, _send=lambda *args: responses.append(args))
    assert HTTPAdminMixin._handle_telemetry_post(handler, "/api/telemetry/tool-accounting", {
        "events": [{"tool": "local_ai_repo"}],
    }) is True
    assert recorded == [{"tool": "local_ai_repo", "operation": "default"}]
    assert responses[0][0] == 200
    assert responses[0][1]["accepted"] == 1
