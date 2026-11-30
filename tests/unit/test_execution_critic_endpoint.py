from types import SimpleNamespace

import pytest

from local_ai_hub.http_post_agent_state import handle_agent_state_verification


@pytest.mark.parametrize("revision_pair,expected_status", [
    (("rev-1", "rev-1"), 200),
    (("rev-1", "rev-2"), 409),
])
def test_critic_endpoint_checks_scope_and_repository_snapshot(
    monkeypatch, revision_pair, expected_status,
):
    from local_ai_hub import http_server

    task = SimpleNamespace(
        task_id="task-1", owner="agent-1",
        context=SimpleNamespace(session_id="session-1"),
        contract=SimpleNamespace(
            acceptance_criteria=("review API",), slo_profile={"verified_execution": {"version": 1, }},
        ),
        checkpoint=SimpleNamespace(state_data={}, affected_paths=("src/api.py",)),
    )
    identity = "ollama:qwen3.5:9b-nvfp4:sha256:" + "a" * 64
    services = SimpleNamespace(adaptive_context_pack=lambda *_args, **_kwargs: {
        "success": True,
        "retrieval": {
            "backend_states": {"semantic_critic": "used"},
            "semantic_critic_identity": {"reviewer_identity": identity, "identity_verified": True},
        },
        "model_warnings": [],
    })
    persisted = []

    class Store:
        def get(self, task_id):
            return task if task_id == task.task_id else None

        def record_execution_critic_review(self, task_id, review, **kwargs):
            persisted.append((task_id, review, kwargs))
            return SimpleNamespace(checkpoint=SimpleNamespace(
                state_data={"_verified_execution_critic_review": review},
            ))

    app = SimpleNamespace(
        agent_verification=SimpleNamespace(
            state_store=SimpleNamespace(enabled=True), task_store=Store(),
            completion=lambda *_args, **_kwargs: SimpleNamespace(
                complete=False, execution={}, unsatisfied_criteria=("review API",), stale_criteria=(),
            ),
        ),
        services=services, repo_tools=None, repo_state=None,
    )
    monkeypatch.setattr(http_server, "APP", app)
    revisions = iter(revision_pair)
    monkeypatch.setattr(http_server, "_completion_revision_or_stop",
                        lambda *_args: (next(revisions), None))
    sent = []
    handler = SimpleNamespace(
        _require_scoped_task=lambda task_id: task_id == "task-1",
        _send=lambda status, payload: sent.append((status, payload)),
    )

    handle_agent_state_verification(handler, {
        "action": "critic_review", "task_id": "task-1", "root": "C:/repo",
    })

    assert sent[0][0] == expected_status
    assert (len(persisted) == 1) is (expected_status == 200)
    if persisted:
        assert persisted[0][0] == "task-1"
        assert persisted[0][1]["status"] == "complete"
        assert persisted[0][2]["current_repository_revision"] == "rev-1"
