"""Native benchmark views must receive failures and uncertainty without replay."""
from unittest.mock import MagicMock

import pytest

from tools import desktop


OPERATIONS = [
    ("benchmark_run", {"prompt": "Example", "num_tokens": 40, "context_tokens": 8192}),
    ("eval_suite", {"suite_name": "default"}),
    ("eval_drift", {"suite_name": "default"}),
    ("prompt_eval", {"template": "Hello {name}", "variables_json": '{"name":"Ada"}'}),
]


@pytest.mark.parametrize("operation,args", OPERATIONS)
@pytest.mark.parametrize("response", [
    {"success": False, "error_code": "invalid_eval_result", "terminal": True, "retryable": False},
    {"success": False, "error": "Request is still running", "outcome_unknown": True,
     "in_progress": True, "job_id": "job-1", "request_id": "req-1", "retryable": False},
    {"success": False, "timed_out": True, "request_not_sent": True,
     "operation_not_started": True, "scheduler_state": "pending"},
])
def test_operation_preserves_structured_failure_or_unknown_without_retry(operation, args, response):
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.post.return_value = response
    result = desktop.dispatch(control, {"op": operation, "args": {**args, "confirmed": True}})
    assert result == response
    assert client.post.call_count == 1
    client.close.assert_called_once()
    client.ensure_server.assert_not_called()


def test_suite_keeps_successful_output_and_failed_case_evidence_together():
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    response = {"success": True, "summary": {"total": 2, "passed": 1, "execution_failures": 1}, "cases": [
        {"case_id": "c1", "passed": True, "response_preview": "return a + b", "duration_ms": 12.5},
        {"case_id": "c2", "passed": False, "status": "unavailable", "error": "Model unavailable"},
    ]}
    client.post.return_value = response
    client.close.side_effect = OSError("cleanup failed")
    assert desktop.dispatch(control, {"op": "eval_suite", "args": {"confirmed": True}}) == response
    client.post.assert_called_once()


@pytest.mark.parametrize("operation,args", OPERATIONS)
def test_offline_operation_stays_unsent_and_does_not_start_hub(operation, args):
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = False
    result = desktop.dispatch(control, {"op": operation, "args": {**args, "confirmed": True}})
    assert result["success"] is False and result["request_not_sent"] is True
    assert result["retryable"] is False
    client.post.assert_not_called()
    client.ensure_server.assert_not_called()
    client.close.assert_called_once()


@pytest.mark.parametrize("failure", [TimeoutError("Timed out waiting for response"), ConnectionError("Disconnected")])
def test_transport_exception_is_unknown_after_submission_and_not_replayed(failure):
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.post.side_effect = failure
    result = desktop.dispatch(control, {"op": "eval_drift", "args": {"confirmed": True}})
    assert result["success"] is False and result["outcome_unknown"] is True
    assert result["request_not_sent"] is False and result["retryable"] is False
    client.post.assert_called_once()
