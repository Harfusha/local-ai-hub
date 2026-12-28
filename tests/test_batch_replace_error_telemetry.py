"""Only exact, known batch prewrite receipts refine operational telemetry."""
import hashlib
import time
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.telemetry_events import TelemetryEventMixin


_ROUTE = "/api/code/batch_replace"
_RAW_PRIVATE = "token=synthetic-secret /synthetic/private/source.py stderr=synthetic-detail"
_KNOWN = [
    (503, "deterministic_engine_disabled", "batch replacement deterministic engine disabled"),
    (503, "lease_store_unavailable", "batch replacement lease store unavailable"),
    (503, "lease_verification_failed", "batch replacement lease verification failed"),
    (504, "batch_replace_git_status_timeout", "batch replacement Git status timed out"),
    (503, "batch_replace_git_status_unavailable", "batch replacement Git status unavailable"),
    (503, "batch_replace_git_status_failed", "batch replacement Git status failed"),
    (504, "batch_replace_git_diff_timeout", "batch replacement Git diff timed out"),
    (503, "batch_replace_git_diff_unavailable", "batch replacement Git diff unavailable"),
    (503, "batch_replace_git_diff_failed", "batch replacement Git diff failed"),
    (503, "batch_replace_source_read_failed", "batch replacement source read failed"),
]


class _CapturedTelemetry(TelemetryEventMixin):
    enabled = True
    mode = "full"

    def __init__(self):
        self.http = []
        self.error_inputs = []
        self.error_rows = []
        self.events = []

    def record_http(self, **event):
        self.http.append(event)

    def record_error(self, *args, **kwargs):
        self.error_inputs.append((args, kwargs))
        return super().record_error(*args, **kwargs)

    def _enqueue(self, kind, payload):
        assert kind == "error"
        self.error_rows.append(payload)

    def record(self, **event):
        self.events.append(event)
        return True


def _receipt(code, **overrides):
    return {
        "success": False, "applied": False, "operation_not_started": True,
        "error_code": code, "error": _RAW_PRIVATE, "terminal": True, "retryable": False,
        "path": "/synthetic/private/source.py",
        **overrides,
    }


def _send(monkeypatch, status, data, *, path=_ROUTE, command="POST", request_path=None):
    telemetry = _CapturedTelemetry()
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        telemetry=telemetry, config={"observability": {"exclude_http_paths": []}},
        debug_traces=None, endpoint_stats=None,
    ))
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    handler.command = command
    handler.path = path
    handler._request_path = path if request_path is None else request_path
    handler._request_started = time.perf_counter()
    handler._trace_request_id = "req_123456789abc"
    handler._trace_id = ""
    handler._request_root = ""
    handler._telemetry_finished = False
    handler._finish_debug_trace = lambda *_a, **_kw: None
    handler._close_trace_context = lambda: None
    handler._agent = lambda: "codex"
    handler.close_connection = False
    handler.wfile = SimpleNamespace(write=lambda body: len(body))
    statuses = []
    handler.send_response = statuses.append
    handler.send_header = lambda *_a: None
    handler.end_headers = lambda: None
    handler._common_headers = lambda **_kw: None
    handler._send(status, data)
    assert len(statuses) == 1
    assert len(telemetry.http) == 1 and telemetry.http[0]["status_code"] == statuses[0]
    return telemetry


def _fingerprint(code, outcome="http_error", route=_ROUTE):
    return hashlib.sha256(f"{outcome}|http|{route}|{code}".encode()).hexdigest()[:16]


@pytest.mark.parametrize(("status", "code", "reason"), _KNOWN)
def test_known_batch_prewrite_receipts_get_fixed_private_diagnostics(monkeypatch, status, code, reason):
    # The actual batch handler supplies 200 with a typed service result; the
    # actual transport normalizer chooses 503/504 from that result.
    receipt = _receipt(code, status_code=status)
    observed = _send(monkeypatch, 200, receipt)
    assert observed.http[0]["status_code"] == status
    assert observed.http[0]["success"] is False
    assert observed.http[0]["error_type"] == "http_error"
    assert observed.http[0]["terminal"] is True and observed.http[0]["retryable"] is False
    assert len(observed.error_inputs) == len(observed.error_rows) == len(observed.events) == 1
    args, kwargs = observed.error_inputs[0]
    assert args == ("http", _ROUTE, reason)
    assert kwargs["error_code_override"] == code
    row = observed.error_rows[0]
    assert row["safe_message"] == "http_error: " + reason
    assert row["fingerprint"] == _fingerprint(code)
    assert observed.events[0]["error_fingerprint"] == row["fingerprint"]
    assert row["retryable"] == 0
    assert all(value not in repr((row, observed.events)) for value in (
        "synthetic-secret", "/synthetic/private", "synthetic-detail",
    ))
    repeated = _send(monkeypatch, status, {**receipt, "error": "completely different private diagnostic"})
    assert repeated.error_rows[0]["fingerprint"] == row["fingerprint"]
    assert repeated.error_rows[0]["safe_message"] == row["safe_message"]


def test_known_codes_separate_old_generic_fingerprint(monkeypatch):
    fingerprints = [
        _send(monkeypatch, status, _receipt(code)).error_rows[0]["fingerprint"]
        for status, code, _ in _KNOWN
    ]
    assert len(set(fingerprints)) == len(_KNOWN)
    assert "302261af5deccabf" not in fingerprints


@pytest.mark.parametrize(("status", "code", "overrides", "route", "command", "request_path"), [
    (503, "token=synthetic-secret", {}, _ROUTE, "POST", None),
    (503, ["batch_replace_git_status_failed"], {}, _ROUTE, "POST", None),
    (503, {"code": "batch_replace_git_status_failed"}, {}, _ROUTE, "POST", None),
    (503, "batch_replace_git_status_failed ", {}, _ROUTE, "POST", None),
    (500, "batch_replace_git_status_failed", {}, _ROUTE, "POST", None),
    (503, "batch_replace_git_status_timeout", {}, _ROUTE, "POST", None),
    (503, "batch_replace_git_status_failed", {"applied": None}, _ROUTE, "POST", None),
    (503, "batch_replace_git_status_failed", {"operation_not_started": 1}, _ROUTE, "POST", None),
    (503, "batch_replace_git_status_failed", {"terminal": False}, _ROUTE, "POST", None),
    (503, "batch_replace_git_status_failed", {"retryable": True}, _ROUTE, "POST", None),
    (503, "batch_replace_git_status_failed", {"outcome_unknown": "unknown"}, _ROUTE, "POST", None),
    (503, "batch_replace_write_failed", {"applied": None}, _ROUTE, "POST", None),
    (503, "batch_replace_git_status_failed", {}, "/api/repo/find_files", "POST", None),
    (503, "batch_replace_git_status_failed", {}, _ROUTE, "GET", None),
    (503, "batch_replace_git_status_failed", {}, "/api/repo/find_files", "POST", _ROUTE),
])
def test_unapproved_or_malformed_receipts_keep_generic_classification(
        monkeypatch, status, code, overrides, route, command, request_path):
    result = _send(monkeypatch, status, _receipt(code, **overrides),
                   path=route, command=command, request_path=request_path)
    assert len(result.error_rows) == 1
    assert result.error_inputs[0][1]["error_code_override"] == "http_request_failed"
    assert result.error_rows[0]["safe_message"] == "http_error: HTTP request failed"
    assert result.error_rows[0]["fingerprint"] == _fingerprint(
        "http_request_failed", route=request_path or route)
    assert "synthetic-secret" not in repr(result.error_rows)


@pytest.mark.parametrize(("status", "code"), [
    (409, "batch_replace_lease_not_found"),
    (422, "batch_replace_git_diff_incomplete"),
])
def test_terminal_client_result_does_not_create_operational_error(monkeypatch, status, code):
    result = _send(monkeypatch, status, _receipt(code))
    assert result.http[0]["success"] is True
    assert result.http[0]["error_type"] == "terminal_client_result"
    assert result.http[0]["terminal"] is True and result.http[0]["retryable"] is False
    assert not result.error_inputs and not result.error_rows and not result.events


@pytest.mark.parametrize("status", [409, 503])
def test_unknown_outcome_keeps_priority_over_even_known_prewrite_code(monkeypatch, status):
    result = _send(monkeypatch, status, _receipt(
        "batch_replace_git_status_failed", outcome_unknown=True, applied=None,
    ))
    assert result.http[0]["success"] is False and result.http[0]["error_type"] == "outcome_unknown"
    assert len(result.error_rows) == 1
    assert result.error_rows[0]["safe_message"] == "outcome_unknown: HTTP request failed"
    assert result.error_rows[0]["fingerprint"] == _fingerprint("http_request_failed", outcome="outcome_unknown")


@pytest.mark.parametrize(("component", "operation", "error_type"), [
    ("ollama", "delegate:fixture", "model_request_failed"),
    ("http", "/api/repo/find_files", "http_error"),
    ("http", _ROUTE, "outcome_unknown"),
    ("http ", _ROUTE, "http_error"),
    ("http", _ROUTE + "?scope=synthetic", "http_error"),
    ("http", _ROUTE, "http_error "),
])
def test_direct_batch_code_override_cannot_classify_other_components_or_routes(
        component, operation, error_type):
    telemetry = _CapturedTelemetry()
    code = "batch_replace_git_status_failed"
    telemetry.record_error(
        component, operation, _RAW_PRIVATE,
        error_type_override=error_type, error_code_override=code,
    )
    row = telemetry.error_rows[0]
    assert "batch replacement" not in row["safe_message"]
    assert row["safe_message"] == row["error_type"] + ": unexpected failure"
    assert row["fingerprint"] == hashlib.sha256(
        "|".join((row["error_type"], row["component"], row["operation"], "")).casefold().encode()
    ).hexdigest()[:16]
    assert "synthetic-secret" not in repr(row)


def test_other_allowlisted_code_semantics_remain_unchanged():
    telemetry = _CapturedTelemetry()
    telemetry.record_error(
        "ollama", "delegate:fixture", _RAW_PRIVATE,
        error_type_override="model_request_failed", error_code_override="local_model_error",
    )
    row = telemetry.error_rows[0]
    assert row["safe_message"] == "model_request_failed: local model inference failed"
    assert "synthetic-secret" not in repr(row)
