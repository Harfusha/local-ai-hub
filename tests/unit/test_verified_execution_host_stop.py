"""Opt-in host continuation must fail open on uncertainty and not loop."""
from unittest.mock import MagicMock
from urllib.parse import urlencode

import pytest

from local_ai_hub import client
from local_ai_hub.repo_plan.host_hooks import _verified_execution_stop


def _fixture(tmp_path, monkeypatch):
    transport = MagicMock()
    transport._online.return_value = True
    task = {
        "task_id": "task_1", "status": "active", "stale": False, "repo_root": str(tmp_path),
        "context": {"session_id": "session_1"},
        "contract": {"slo_profile": {"verified_execution": {"version": 1, "host_continuation": True}}},
        "checkpoint": {"blockers": []},
    }
    execution = {
        "checkpoint_blocker_count": 0,
        "next_obligation": {"criterion": "untrusted text that must not enter the host prompt"},
        "ready_for_completion_attempt": False,
    }
    transport.get.return_value = {
        "success": True,
        "tasks": [task],
        "has_more": False,
        "query_truncated": False,
    }
    transport.post.return_value = {
        "success": True,
        "completion": {"complete": False, "execution": execution},
    }
    monkeypatch.setattr(client, "HubClient", lambda **kwargs: transport)
    payload = {"session_id": "session_1", "stop_hook_active": False}
    return transport, task, execution, payload


def _assert_task_list_request(transport, tmp_path):
    query = urlencode({
        "root": str(tmp_path), "status": "active", "limit": 20, "include_counts": "false",
    })
    transport.get.assert_called_once_with(f"/api/agent-state/tasks?{query}", timeout=0.75)


def test_verified_execution_host_stop_continues_once_for_exact_session(tmp_path, monkeypatch):
    transport, _, _, payload = _fixture(tmp_path, monkeypatch)
    decision = _verified_execution_stop(tmp_path, payload)
    assert decision["decision"] == "block"
    assert "untrusted text" not in decision["reason"]
    _assert_task_list_request(transport, tmp_path)
    transport.post.assert_called_once_with("/api/agent-state/verification", {
        "action": "completion", "root": str(tmp_path), "task_id": "task_1",
    }, timeout=1.5)
    assert _verified_execution_stop(tmp_path, {**payload, "stop_hook_active": True}) == {}
    _assert_task_list_request(transport, tmp_path)
    assert transport.post.call_count == 1
    transport.close.assert_called_once()


def test_verified_execution_host_stop_names_open_problem_recovery(tmp_path, monkeypatch):
    transport, _, execution, payload = _fixture(tmp_path, monkeypatch)
    execution["progress"] = {
        "status": "open_blocking_problem",
        "recommended_action": "untrusted task text must not enter the host prompt",
    }
    decision = _verified_execution_stop(tmp_path, payload)
    assert decision["decision"] == "block"
    assert "authorized signed disposition" in decision["reason"]
    assert "untrusted task text" not in decision["reason"]
    _assert_task_list_request(transport, tmp_path)
    transport.post.assert_called_once_with("/api/agent-state/verification", {
        "action": "completion", "root": str(tmp_path), "task_id": "task_1",
    }, timeout=1.5)


@pytest.mark.parametrize("case", ["other_session", "opt_out", "blocked", "scope", "stagnation", "repeated_failure", "checkpoint_loop", "checkpoint_cycle", "checkpoint_churn", "knowledge_conflict", "knowledge_missing", "owner_handoff", "offline", "background"])
def test_verified_execution_host_stop_does_not_prevent_exit(tmp_path, monkeypatch, case):
    transport, task, execution, payload = _fixture(tmp_path, monkeypatch)
    if case == "other_session":
        task["context"]["session_id"] = "different"
    elif case == "opt_out":
        task["contract"]["slo_profile"]["verified_execution"]["host_continuation"] = False
    elif case == "blocked":
        task["checkpoint"]["blockers"] = ["needs operator"]
    elif case == "scope":
        execution["scope_check"] = {"complete": False}
    elif case == "stagnation":
        execution["progress"] = {"status": "no_recent_verified_evidence"}
    elif case == "repeated_failure":
        execution["progress"] = {"status": "repeated_failed_verification"}
    elif case == "checkpoint_loop":
        execution["progress"] = {"status": "repeated_checkpoint_pattern"}
    elif case == "checkpoint_cycle":
        execution["progress"] = {"status": "checkpoint_cycle"}
    elif case == "checkpoint_churn":
        execution["progress"] = {"status": "checkpoint_churn_without_evidence"}
    elif case in {"knowledge_conflict", "knowledge_missing"}:
        task["contract"]["slo_profile"]["verified_execution"]["knowledge_guard"] = True
        if case == "knowledge_conflict":
            execution["knowledge_check"] = {"complete": False, "status": "contradictions"}
    elif case == "owner_handoff":
        execution["problems"] = {"owner_handoff_criteria": [execution["next_obligation"]["criterion"]]}
    elif case == "offline":
        transport._online.return_value = False
    elif case == "background":
        payload["background_tasks"] = [{"id": "running"}]
    assert _verified_execution_stop(tmp_path, payload) == {}
    if case in {"offline", "background"}:
        transport.get.assert_not_called()
        transport.post.assert_not_called()
    else:
        _assert_task_list_request(transport, tmp_path)
        if case in {"other_session", "opt_out", "blocked"}:
            transport.post.assert_not_called()
        else:
            transport.post.assert_called_once_with("/api/agent-state/verification", {
                "action": "completion", "root": str(tmp_path), "task_id": "task_1",
            }, timeout=1.5)
