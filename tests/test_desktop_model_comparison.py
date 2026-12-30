"""Both requested model comparisons survive independent failure or uncertainty."""
from unittest.mock import MagicMock

import pytest

from tools import desktop


def compare(first, second):
    control = MagicMock()
    clients = [MagicMock(), MagicMock()]
    for client, result in zip(clients, (first, second)):
        client._online.return_value = True
        if isinstance(result, Exception):
            client.post.side_effect = result
        else:
            client.post.return_value = result
    control._client.side_effect = clients
    result = desktop.dispatch(control, {
        "op": "compare", "args": {"prompt": "Explain this exact input", "confirmed": True},
    })
    return result, clients


@pytest.mark.parametrize("failed_tier", ["auto", "high"])
def test_comparison_preserves_successful_arm_and_attempts_both_routes(failed_tier):
    success = {"success": True, "text": "Useful completed answer", "model": "model-a", "request_id": "req_good"}
    failure = {"success": False, "error": "Model unavailable", "request_id": "req_bad", "terminal": True}
    outcomes = [failure, success] if failed_tier == "auto" else [success, failure]
    report, clients = compare(*outcomes)

    assert report["kind"] == "model_comparison"
    assert report["state"] == "partial"
    assert report["partial"] is True and report["success"] is False
    assert report["outcome_unknown"] is False
    assert report[failed_tier]["state"] == "failed"
    assert report[failed_tier]["result"] == failure
    good_tier = "high" if failed_tier == "auto" else "auto"
    assert report[good_tier]["result"] == success
    for tier, client in zip(("auto", "high"), clients):
        client.post.assert_called_once_with(
            "/api/delegate", {"task": "Explain this exact input", "complexity": tier}, timeout=360.0,
        )
        client.close.assert_called_once()
        assert report[tier]["elapsed_seconds"] >= 0


@pytest.mark.parametrize("uncertain", [
    {"success": False, "outcome_unknown": True, "request_id": "req_unknown", "error": "Connection lost"},
    {"success": False, "in_progress": True, "retryable": True, "request_id": "req_running"},
    {"text": "No operation outcome was reported"},
    "invalid response",
    TimeoutError("timed out waiting for inference"),
])
def test_uncertain_arm_is_not_relabelled_as_failure_or_retried(uncertain):
    success = {"success": True, "text": "Independent second result"}
    report, clients = compare(uncertain, success)

    assert report["state"] == "unknown"
    assert report["outcome_unknown"] is True and report["retryable"] is False
    assert report["partial"] is True
    assert report["auto"]["state"] == "unknown"
    assert report["high"]["result"] == success
    if isinstance(uncertain, dict):
        assert report["auto"]["result"] == uncertain
    for client in clients:
        assert client.post.call_count == 1
        client.close.assert_called_once()


def test_both_failures_remain_visible_without_fabricating_a_successful_comparison():
    first = {"success": False, "error": "Automatic route disabled"}
    second = {"success": False, "error": "High route disabled"}
    report, _ = compare(first, second)
    assert report["state"] == "failed"
    assert report["success"] is False and report["partial"] is False
    assert report["auto"]["result"] == first
    assert report["high"]["result"] == second


def test_offline_hub_is_never_started_and_requests_are_explicitly_unsent():
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = False
    report = desktop.dispatch(control, {"op": "compare", "args": {"prompt": "Example", "confirmed": True}})
    client.post.assert_not_called()
    client.ensure_server.assert_not_called()
    assert client.close.call_count == 2
    for tier in ("auto", "high"):
        assert report[tier]["state"] == "not_sent"
        assert report[tier]["result"]["request_not_sent"] is True
    assert report["outcome_unknown"] is False


def test_client_cleanup_failure_does_not_erase_completed_inference():
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.post.return_value = {"success": True, "text": "Completed before client close"}
    client.close.side_effect = OSError("close failed")
    report = desktop.dispatch(control, {"op": "compare", "args": {"prompt": "Example", "confirmed": True}})
    assert report["success"] is True
    assert report["auto"]["result"]["text"] == "Completed before client close"
    assert report["high"]["result"]["text"] == "Completed before client close"


@pytest.mark.parametrize("args", [
    {"prompt": "Unconfirmed"},
    {"confirmed": True, "prompt": ""},
    {"confirmed": True, "prompt": "x" * 12001},
])
def test_invalid_or_unconfirmed_comparison_never_opens_a_client(args):
    control = MagicMock()
    with pytest.raises(ValueError):
        desktop.dispatch(control, {"op": "compare", "args": args})
    control._client.assert_not_called()


@pytest.mark.parametrize("other,state,partial,other_state", [
    ({"success": True, "text": "Stored preview", "artifact": {"id": "full"}}, "partial", True, "succeeded"),
    ({"success": True, "text": "Another prefix", "output_truncated": True, "artifact_unavailable": True}, "incomplete", False, "incomplete"),
    ({"success": False, "outcome_unknown": True}, "unknown", False, "unknown"),
    ({"success": False, "error": "Provider unavailable"}, "incomplete", False, "failed"),
])
def test_comparison_never_calls_truncated_delivery_a_complete_response(other, state, partial, other_state):
    truncated = {
        "success": True, "model": "fixture-model", "text": "Retained prefix",
        "final_response_produced": True, "final_response_status": "produced",
        "artifact": None, "artifact_unavailable": True, "output_truncated": True,
        "cache_hit": False, "eval_count": 40, "eval_duration_ns": 2_000_000_000,
    }
    for tier in ("auto", "high"):
        ends = (truncated, other) if tier == "auto" else (other, truncated)
        report, clients = compare(*ends)
        peer = "high" if tier == "auto" else "auto"
        assert report["success"] is False
        assert report["state"] == state and report["partial"] is partial
        assert report["outcome_unknown"] is (state == "unknown")
        assert report[tier]["state"] == "incomplete"
        assert report[tier]["result"] == truncated and report[tier]["result"]["success"] is True
        assert report[peer]["state"] == other_state and report[peer]["result"] == other
        for client in clients:
            assert client.post.call_count == 1
            client.close.assert_called_once()


def test_comparison_keeps_artifact_backed_preview_a_successful_response():
    preview = {"success": True, "text": "Stored preview", "artifact": {"id": "full", "full_chars": 8192}}
    report, clients = compare(preview, {**preview, "output_truncated": False})
    assert report["success"] is True and report["state"] == "completed"
    assert report["auto"]["state"] == report["high"]["state"] == "succeeded"
    for client in clients:
        assert client.post.call_count == 1
        client.close.assert_called_once()
