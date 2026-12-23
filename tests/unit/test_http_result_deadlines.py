import pytest

from local_ai_hub.http_server import _api_result_http_response


@pytest.mark.parametrize(("result", "expected"), [
    ({"error_code": "gpu_reserved", "timed_out": True}, 503),
    ({"error_code": "gpu_outcome_unknown", "timed_out": True}, 409),
    ({"error_code": "local_model_error", "timed_out": True}, 502),
    ({"error_code": "embedding_wait_timeout", "outcome_unknown": True}, 504),
    ({"error_code": "deadline_exceeded"}, 504),
    ({"status_code": 429, "timed_out": True}, 429),
])
def test_http_timeout_preserves_specific_failure(result, expected):
    status, body = _api_result_http_response({"success": False, **result})
    assert status == expected
    assert body["status_code"] == expected
    assert body.get("outcome_unknown") == result.get("outcome_unknown")
