from types import SimpleNamespace

import pytest

from local_ai_hub.service_commands import ServiceCommandMixin


@pytest.mark.parametrize("state", [
    "outcome_unknown", "in_progress", "cleanup_unconfirmed", "partial", "output_truncated",
    "cancelled", "timed_out", "preempted",
])
def test_batch_never_reports_incomplete_item_as_completed(state):
    service = ServiceCommandMixin()
    service.router = SimpleNamespace(classify=lambda *_a: {"model": "fixture"})
    service.scheduler = SimpleNamespace(status=lambda: {})
    calls = []

    def delegate(item, **_kwargs):
        calls.append(item["task"])
        if item["task"] == "uncertain":
            return {"success": True, state: True, "text": "incomplete"}
        return {"success": True, "text": "completed"}

    service.delegate = delegate
    result = service.batch_delegate({"tasks": [
        {"id": "one", "task": "uncertain"}, {"id": "two", "task": "independent"},
    ]})
    assert calls == ["uncertain", "independent"]
    assert result["success"] is False
    assert result["partial"] is True
    assert result["results"][0]["success"] is False
    assert result["results"][1]["success"] is True
    if state in {"outcome_unknown", "in_progress", "cleanup_unconfirmed"}:
        assert result[state] is True
        assert result["retryable"] is False
        assert result["next_action"] == "inspect_individual_results"


def test_batch_unknown_survives_mcp_projection(monkeypatch, mcp_diagnostics_enabled):
    from local_ai_hub import mcp_server

    service = ServiceCommandMixin()
    service.router = SimpleNamespace(classify=lambda *_a: {"model": "fixture"})
    service.scheduler = SimpleNamespace(status=lambda: {})
    service.delegate = lambda item, **_kw: (
        {"success": False, "outcome_unknown": True, "retryable": False}
        if item["task"] == "unknown" else {"success": True, "text": "done"}
    )
    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda _path, payload, **_kw: service.batch_delegate(payload))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    result = mcp_server.local_ai_task(action="batch", tasks=[
        {"id": "one", "task": "unknown"}, {"id": "two", "task": "done"},
    ])
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert result["partial"] is True
    assert result["results"][0]["id"] == "one"


def test_batch_with_only_truncated_output_is_partial_not_complete():
    service = ServiceCommandMixin()
    service.router = SimpleNamespace(classify=lambda *_a: {"model": "fixture"})
    service.scheduler = SimpleNamespace(status=lambda: {})
    service.delegate = lambda *_a, **_kw: {"success": True, "output_truncated": True, "text": "prefix"}
    result = service.batch_delegate({"tasks": [{"task": "one"}]})
    assert result["success"] is False
    assert result["partial"] is True
    assert result["retryable"] is False
