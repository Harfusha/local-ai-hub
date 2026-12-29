from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.http_post_memory import handle_agent_state_memory


@pytest.mark.parametrize("action", [
    "relation_record", "record_relation", "relation_find", "find_relations",
    "relation_traverse", "traverse_graph",
])
def test_memory_relation_http_actions_are_rejected(monkeypatch, action):
    # Relation operations are deliberately unavailable through this endpoint.
    state = SimpleNamespace(enabled=True)
    app = SimpleNamespace(agent_memory=SimpleNamespace(state_store=state))
    monkeypatch.setattr(http_server, "APP", app)
    responses = []
    handler = SimpleNamespace(
        _agent=lambda: "test-agent",
        _send=lambda status, body: responses.append((status, body)),
    )
    handle_agent_state_memory(handler, {
        "action": action, "root": "unused", "repository_id": "repo-a",
        "source_entity": "source", "target_entity": "target",
    })
    assert responses == [(403, {
        "success": False,
        "error": "memory relations are unavailable through this endpoint",
        "terminal": True,
        "retryable": False,
    })]
