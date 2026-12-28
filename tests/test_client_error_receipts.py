from __future__ import annotations

import json
from io import BytesIO
from urllib.error import HTTPError

import pytest

from local_ai_hub import client as client_module
from local_ai_hub.client import HubClient


@pytest.fixture
def client(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n\n"
        "[server]\nport = 39123\nstate_dir = '" + (tmp_path / "state").as_posix() + "'\n",
        encoding="utf-8",
    )
    instance = HubClient(config_path=str(config), auto_start=False)
    yield instance
    instance.close()


@pytest.mark.parametrize("body", [b"[" * 10000 + b"]" * 10000, b"1" * 5000])
@pytest.mark.parametrize("mutation", [False, True])
def test_unparseable_response_preserves_mutation_uncertainty(client, monkeypatch, body, mutation):
    monkeypatch.setattr(client, "_open", lambda *args, **kwargs: body)
    result = client.request("/api/command", {}) if mutation else client.get("/health")
    assert result["error"] == "invalid JSON response"
    assert result.get("outcome_unknown", False) is mutation
    if mutation:
        assert result["retryable"] is False


def _http_error(client, monkeypatch, status, body):
    stream = body if isinstance(body, BytesIO) else BytesIO(body)
    calls = []

    def pooled_open(method, path, _body, headers, _timeout):
        calls.append((method, path, headers["X-LocalAI-Request-ID"]))
        raise HTTPError(f"{client.base_url}{path}", status, "upstream failure", {}, stream)

    monkeypatch.setattr(client, "_pooled_open", pooled_open)
    return stream, calls


def _assert_unknown(result, status, stream, calls, *, terminal=False):
    assert len(calls) == 1
    assert stream.closed
    assert result["success"] is False
    assert result["status_code"] == status
    assert result["request_id"] == calls[0][2]
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert result["terminal"] is terminal


@pytest.mark.parametrize("status", [500, 502, 504])
@pytest.mark.parametrize("body", [b"", b"<html>gateway error</html>", b"[]", b"null", b'"upstream error"', b"42", b"\xff"])
def test_mutation_http_error_without_object_receipt_is_unknown(client, monkeypatch, status, body):
    stream, calls = _http_error(client, monkeypatch, status, body)

    result = client.request("/api/command", {"command": "private payload"})

    _assert_unknown(result, status, stream, calls)
    assert "private payload" not in repr(result)


@pytest.mark.parametrize("receipt", [
    {},
    {"error": "upstream did not return an operation receipt", "error_code": "gateway_failure"},
    {"success": True, "operation_id": "operation-7"},
    {"success": True, "operation_not_started": True},
    {"success": "false", "error": "malformed success flag"},
    {"success": 0, "error": "malformed success flag"},
    {"success": False, "outcome_unknown": True, "error_code": "receipt_lost"},
    {"success": False, "outcome_unknown": True, "retryable": True, "terminal": False},
])
def test_unverified_or_uncertain_mutation_http_receipt_cannot_authorize_retry(client, monkeypatch, receipt):
    stream, calls = _http_error(client, monkeypatch, 502, json.dumps(receipt).encode())

    result = client.request("/api/command", {"command": "apply"})

    _assert_unknown(
        result, 502, stream, calls,
        terminal=False,  # Unknown outcomes cannot authorize fallback.
    )
    for key, value in receipt.items():
        if key not in {"success", "outcome_unknown", "retryable", "terminal"}:
            assert result[key] == value


@pytest.mark.parametrize(("status", "receipt", "retryable"), [
    (400, {"success": False, "error": "invalid command", "terminal": True}, False),
    (403, {"success": False, "error": "permission denied", "retryable": False}, False),
    (429, {"success": False, "error": "queue full", "retryable": True}, True),
    (500, {"success": False, "error": "explicit operation failure", "retryable": False}, False),
    (503, {"success": False, "error": "hub starting up"}, True),
    (503, {"error": "operation has not started", "operation_not_started": True}, True),
    (409, {"success": False, "error": "revision changed", "operation_not_started": True}, False),
])
def test_verified_mutation_http_rejections_preserve_delivery_and_error_metadata(
    client, monkeypatch, status, receipt, retryable
):
    receipt = {**receipt, "request_id": "server-receipt-id", "error_code": "rejected", "details": {"revision": 7}}
    stream, calls = _http_error(client, monkeypatch, status, json.dumps(receipt).encode())

    result = client.request("/api/command", {"command": "apply"})

    assert len(calls) == 1
    assert stream.closed
    assert result == {
        **receipt,
        "success": False,
        "status_code": status,
        "retryable": retryable,
        # A transport-derived terminal state cannot authorize native fallback.
        "terminal": not retryable and receipt.get("terminal") is True and receipt.get("retryable") is False,
    }


@pytest.mark.parametrize("method", ["get", "request"])
@pytest.mark.parametrize(("status", "body"), [(500, b"bad JSON"), (502, b"[]"), (504, b'{"success":true}')])
def test_read_safe_http_errors_preserve_status_retryability(client, monkeypatch, method, status, body):
    stream, calls = _http_error(client, monkeypatch, status, body)

    result = client.get("/health") if method == "get" else client.request("/api/search", {}, replay_safe=True)

    assert len(calls) == 1
    assert stream.closed
    assert result["success"] is False
    assert result["status_code"] == status
    assert result["request_id"] == calls[0][2]
    assert result["retryable"] is True
    assert result["terminal"] is False
    assert not result.get("outcome_unknown")


def test_mutation_http_error_body_read_failure_is_unknown_and_closed(client, monkeypatch):
    class BrokenStream(BytesIO):
        def read(self, *_args, **_kwargs):
            raise OSError("error body disconnected")

    stream, calls = _http_error(client, monkeypatch, 504, BrokenStream())

    result = client.request("/api/command", {"command": "apply"})

    _assert_unknown(result, 504, stream, calls)


def test_mutation_http_error_decoder_recursion_failure_is_unknown_and_closed(client, monkeypatch):
    body = b'{"receipt":"nested beyond decoder limit"}'
    stream, calls = _http_error(client, monkeypatch, 500, body)
    original_loads = client_module.json.loads

    def parse_receipt(value, *args, **kwargs):
        if value == body.decode():
            raise RecursionError("JSON decoder nesting limit")
        return original_loads(value, *args, **kwargs)

    monkeypatch.setattr(client_module.json, "loads", parse_receipt)

    result = client.request("/api/command", {"command": "apply"})

    _assert_unknown(result, 500, stream, calls)
