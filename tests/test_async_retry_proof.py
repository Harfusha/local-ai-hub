import pytest

from test_async_jobs import _manager, _wait_for_terminal


@pytest.mark.parametrize("retryable, state", [(None, "failed"), (True, "outcome_unknown")])
def test_failure_without_replay_proof_is_not_dispatched_again(tmp_path, retryable, state):
    manager, _scheduler = _manager(tmp_path)
    calls = []

    def execute(action, payload):
        calls.append(action)
        result = {"success": False, "error": "controlled failure"}
        if retryable is not None:
            result["retryable"] = retryable
        return result

    manager.executor = execute
    try:
        submitted = manager.submit("reason", {"task": "fixture", "request_id": "stable-fixture"})
        status = _wait_for_terminal(manager, submitted["job_id"], state)
        assert status["state"] == state
        assert calls == ["reason"]
    finally:
        manager.close()
