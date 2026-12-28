"""Typed model retry receipts through ordinary vision, with synthetic images."""
from __future__ import annotations

import pytest

from local_ai_hub.ollama import _model_http_failure
from local_ai_hub.operation_contracts import validate_operation_output
from local_ai_hub.vision_runtime import vision_generation_error
from test_vision_service import _services


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_vision_preserves_nonretryable_physical_provider_http_failure(tmp_path, status):
    services, runtime, image = _services(tmp_path)
    raw = _model_http_failure("/api/generate", status,
                              f"HTTP {status}: service unavailable, synthetic private payload", 0)
    assert raw is not None and raw["terminal"] is True and raw["retryable"] is False
    runtime.request.return_value = raw
    actual = services.vision({"image": str(image)})
    assert actual["success"] is False and actual["terminal"] is True and actual["retryable"] is False
    assert actual["error_code"] == raw["error_code"] == "provider_http_error"
    assert "retry the request" not in actual["error"]
    assert "synthetic private payload" not in str(actual)
    assert "_lah_provider" not in actual and "_lah_retry_count" not in actual
    assert validate_operation_output("local_ai_task", "vision", actual) is None
    assert [call.args[0] for call in runtime.request.call_args_list] == ["/api/show", "/api/generate"]


def test_typed_http_failure_body_does_not_prove_model_missing():
    receipt = _model_http_failure("/api/generate", 503, "HTTP 503: model not found", 0)
    actual = vision_generation_error(receipt, "synthetic-vl")
    assert actual["error_code"] == "provider_http_error"
    assert actual["terminal"] and not actual["retryable"]
    assert "unsupported" not in actual
    assert vision_generation_error({"error": "HTTP 404: model not found"}, "synthetic-vl")["unsupported"] is True


@pytest.mark.parametrize("receipt,expected", [
    ({"terminal": False, "retryable": False, "error": "temporarily unavailable"}, (False, False)),
    ({"terminal": False, "retryable": True, "error": "generic error"}, (False, True)),
    ({"terminal": True, "error": "timeout"}, (True, False)),
    ({"retryable": False, "error": "timeout"}, (False, False)),
    ({"terminal": True, "retryable": True, "error": "timeout"}, (True, False)),
    ({"terminal": "false", "retryable": 1, "error": "timeout"}, (False, True)),
    ({"error": "timeout"}, (False, True)),
    ({"error": "generic error"}, (True, False)),
])
def test_typed_and_legacy_generation_receipts(receipt, expected):
    result = vision_generation_error(receipt, "synthetic-vl")
    assert result is not None
    assert (result["terminal"], result["retryable"]) == expected
    assert ("retry the request" in result["error"]) is expected[1]


def test_error_code_is_bounded_machine_label_not_raw_payload():
    receipt = {"error": "timeout", "terminal": True, "retryable": False}
    for code in ("", 7, "sensitive code with spaces", "x" * 129, "private://payload"):
        result = vision_generation_error({**receipt, "error_code": code}, "synthetic-vl")
        assert "error_code" not in result
    result = vision_generation_error({**receipt, "error_code": "native_backend_error"}, "synthetic-vl")
    assert result["error_code"] == "native_backend_error"


def test_existing_unknown_outcome_guard_keeps_one_dispatch(tmp_path):
    services, runtime, image = _services(tmp_path)
    runtime.request.return_value = {"error": "connection timeout", "outcome_unknown": True,
                                    "cleanup_unconfirmed": True, "in_progress": True,
                                    "terminal": False, "retryable": True, "error_code": "native_outcome_unknown"}
    result = services.vision({"image": str(image)})
    assert result["success"] is False and result["retryable"] is False
    assert result["outcome_unknown"] and result["cleanup_unconfirmed"] and result["in_progress"]
    assert result["error_code"] == "native_outcome_unknown"
    assert [call.args[0] for call in runtime.request.call_args_list] == ["/api/show", "/api/generate"]
