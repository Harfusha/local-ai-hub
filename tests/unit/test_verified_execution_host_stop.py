"""Verify that the host consumes only a scoped, one-shot Stop decision."""
from unittest.mock import MagicMock
from urllib.parse import urlencode

import pytest

from local_ai_hub import client
from local_ai_hub.http_api_get import _host_stop_continuation
from local_ai_hub.repo_plan.host_hooks import _verified_execution_stop


def _fixture(monkeypatch):
    transport = MagicMock()
    transport.get.return_value = {"success": True, "continuation": "remaining_work"}
    monkeypatch.setattr(client, "HubClient", lambda **kwargs: transport)
    return transport, {"session_id": "session_1", "stop_hook_active": False}


def test_verified_execution_host_stop_continues_once_for_exact_session(tmp_path, monkeypatch):
    transport, payload = _fixture(monkeypatch)
    decision = _verified_execution_stop(tmp_path, payload)
    assert decision["decision"] == "block"
    assert "next obligation" in decision["reason"]
    assert _verified_execution_stop(tmp_path, {**payload, "stop_hook_active": True}) == {}
    query = urlencode({"root": str(tmp_path), "stop_session_id": "session_1"})
    transport.get.assert_called_once_with(
        f"/api/agent-state/tasks?{query}", timeout=2.25, requires_heavy_work=False,
    )
    transport.post.assert_not_called()
    transport.close.assert_called_once()


@pytest.mark.parametrize("background", [{"background_tasks": [{"id": "running"}]}, {"session_crons": ["cron"]}])
def test_verified_execution_host_stop_lets_background_work_exit(tmp_path, monkeypatch, background):
    transport, payload = _fixture(monkeypatch)
    assert _verified_execution_stop(tmp_path, {**payload, **background}) == {}
    transport.get.assert_not_called()


def test_verified_execution_host_stop_lets_offline_host_exit(tmp_path, monkeypatch):
    transport, payload = _fixture(monkeypatch)
    transport.get.side_effect = TimeoutError
    assert _verified_execution_stop(tmp_path, payload) == {}
    transport.get.assert_called_once()
    transport.close.assert_called_once()


def test_verified_execution_host_stop_names_open_problem_recovery(tmp_path, monkeypatch):
    transport, payload = _fixture(monkeypatch)
    transport.get.return_value = {
        "success": True, "continuation": "resolve_blocking_problem", "reason": "untrusted task text",
    }
    decision = _verified_execution_stop(tmp_path, payload)
    assert decision["decision"] == "block"
    assert "authorized signed disposition" in decision["reason"]
    assert "untrusted task text" not in decision["reason"]
    assert _verified_execution_stop(tmp_path, {**payload, "stop_hook_active": True}) == {}
    transport.get.assert_called_once()
    transport.post.assert_not_called()


@pytest.mark.parametrize("status", [
    "checkpoint_blocked", "no_recent_verified_evidence",
    "repeated_failed_verification", "repeated_completion_attempts",
    "completion_attempt_history_unavailable", "repeated_checkpoint_pattern",
    "checkpoint_cycle", "checkpoint_churn_without_evidence",
])
def test_stop_decision_never_continues_blocked_execution(status):
    execution = {
        "checkpoint_blocker_count": 0, "progress": {"status": status},
        "next_obligation": {"criterion": "run test"},
    }
    assert _host_stop_continuation({"complete": False, "execution": execution}, {}) is None


@pytest.mark.parametrize(("extra", "config"), [
    ({"checkpoint_blocker_count": 1}, {}),
    ({"scope_check": {"complete": False}}, {}),
    ({}, {"knowledge_guard": True}),
    ({"knowledge_check": {"complete": False}}, {"knowledge_guard": True}),
    ({"problems": {"owner_handoff_criteria": ["run test"]}}, {}),
])
def test_stop_decision_respects_scope_knowledge_and_owner_gates(extra, config):
    execution = {"checkpoint_blocker_count": 0, "next_obligation": {"criterion": "run test"}, **extra}
    assert _host_stop_continuation({"complete": False, "execution": execution}, config) is None


def test_stop_decision_distinguishes_completion_from_remaining_work():
    execution = {"checkpoint_blocker_count": 0, "next_obligation": {"criterion": "run test"}}
    assert _host_stop_continuation({"complete": False, "execution": execution}, {}) == "remaining_work"
    assert _host_stop_continuation({
        "complete": True, "execution": {"checkpoint_blocker_count": 0, "ready_for_completion_attempt": True},
    }, {}) == "verify_completion"
    execution["progress"] = {"status": "open_blocking_problem"}
    assert _host_stop_continuation({"complete": False, "execution": execution}, {}) == "resolve_blocking_problem"
