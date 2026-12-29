"""Direct HTTP Assist field admission is typed and never dispatches invalid work."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.http_api_post import HttpPostHelpersMixin
from local_ai_hub.service_bounded_assist import ServiceBoundedAssistMixin


class _Fixture(ServiceBoundedAssistMixin):
    def __init__(self, value=None, span=None):
        self.config = {"models": {"primary": "fixture"}}
        self.calls = []
        self.value = value
        self.span = span

    def _generate(self, model, *_args, **_kwargs):
        self.calls.append(model)
        return {"success": True, "model": model, "text": json.dumps(
            {"fields": {"value": {"value": self.value, "span": self.span}}}
        )}


def _request(field_type, text="Value: 12."):
    return {"task_kind": "extract", "purpose": "fixture_check", "language": "en",
            "text": text, "fields": {"value": field_type}}


def _http_receipt(monkeypatch, service, payload):
    replies = []
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(services=service))
    router = SimpleNamespace(headers={}, _send=lambda status, receipt: replies.append((status, receipt)))
    HttpPostHelpersMixin._handle_post_cancellable_task_service(
        router, payload, route_ids=("post_assist_1",)
    )
    assert len(replies) == 1
    return replies[0]


@pytest.mark.parametrize("field_type", ([], {}, ["integer"], {"type": "integer"}, None, False, 0, "", "unknown"))
def test_invalid_extract_field_type_is_rejected_before_generation(monkeypatch, field_type):
    service = _Fixture()
    payload = _request(field_type)
    direct = service.assist(payload)
    status, receipt = _http_receipt(monkeypatch, service, payload)
    assert status == 400 == receipt["status_code"]
    assert receipt["error_code"] == "invalid_assist_fields"
    assert receipt["success"] is False and receipt["complete"] is False
    assert receipt["terminal"] is True and receipt["retryable"] is False
    assert receipt["operation_not_started"] is True
    assert http_server._api_result_http_response(direct) == (status, receipt)
    assert service.calls == []


@pytest.mark.parametrize(("field_type", "text", "value", "span"), (
    ("string", "Value: Ada.", "Ada", "Ada"),
    ("integer", "Value: 12.", 12, "12"),
    ("number", "Value: 12.5.", 12.5, "12.5"),
    ("boolean", "Value: true.", True, "true"),
))
def test_valid_extract_field_type_preserves_verified_output(monkeypatch, field_type, text, value, span):
    service = _Fixture(value, span)
    status, receipt = _http_receipt(monkeypatch, service, _request(field_type, text))
    assert status == 200 and receipt["success"] is True and receipt["complete"] is True
    assert receipt["result"]["fields"]["value"] == {"value": value, "span": span}
    assert service.calls == ["fixture"]
