"""Verify explicit continuation decisions and retired automatic Stop hooks."""
import pytest

from local_ai_hub.http_api_get import _host_stop_continuation
from local_ai_hub.repo_plan import host_hooks


@pytest.mark.parametrize("host", ["codex", "claude"])
def test_stop_hook_does_not_contact_hub_or_block_exit(tmp_path, monkeypatch, host):
    from local_ai_hub import client

    def unexpected_client(**kwargs):
        raise AssertionError("Stop must not start a Hub client")

    monkeypatch.setattr(client, "HubClient", unexpected_client)
    assert host_hooks.handle_host_event(tmp_path, host, {
        "hook_event_name": "Stop", "session_id": "session_1", "cwd": str(tmp_path),
    }) == {}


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
