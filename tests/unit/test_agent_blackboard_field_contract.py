from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.agent_blackboard import BlackboardStore, scoped_board_id
from local_ai_hub.http_post_agent_state import handle_agent_state_blackboard
from local_ai_hub.http_server import Handler, RequestBodyError


@pytest.mark.parametrize("field", ["key", "value", "approver", "sections", "record"])
def test_blackboard_post_rejects_retired_fields_before_binding(field):
    with pytest.raises(RequestBodyError, match="unsupported blackboard field"):
        Handler._validate_payload("/api/agent-state/blackboard", {"action": "update", field: "legacy"})


@pytest.mark.parametrize(
    ("field", "canonical_field"),
    [("key", "section"), ("value", "content"), ("approver", "author"), ("sections", "remote_sections"), ("record", "remote_sections")],
)
def test_blackboard_post_rejects_retired_fields_even_with_canonical_value(field, canonical_field):
    payload = {"action": "update", canonical_field: "current", field: "legacy"}
    with pytest.raises(RequestBodyError, match="unsupported blackboard field"):
        Handler._validate_payload("/api/agent-state/blackboard", payload)


@pytest.mark.parametrize("field", ["key", "value", "approver", "sections", "record"])
def test_blackboard_binder_rejects_retired_fields_before_task_binding(field):
    handler = object.__new__(Handler)
    responses = []
    handler._send = lambda status, body: responses.append((status, body))

    # _bind_task_payload is deliberately absent: a retired field must fail first.
    assert handler._bind_task_board_payload({"action": "update", field: "legacy"}) is False
    assert responses[0][0] == 400
    assert "unsupported blackboard field" in responses[0][1]["error"]


def test_blackboard_binder_requires_explicit_board_id():
    handler = object.__new__(Handler)
    handler._bind_task_payload = lambda payload: True
    handler._require_scoped_task = lambda task_id: task_id
    responses = []
    handler._send = lambda status, body: responses.append((status, body))
    payload = {"action": "get", "task_id": "task-123"}

    assert handler._bind_task_board_payload(payload) is False
    assert responses[0][0] == 400
    assert "board_id" in responses[0][1]["error"]


def test_blackboard_post_projects_the_bound_checkout(tmp_path, monkeypatch):
    store = BlackboardStore(tmp_path / "boards.sqlite3")
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_blackboard=store))
    responses = []
    handler = SimpleNamespace(_send=lambda status, body: responses.append((status, body)))
    for folder, content in (("primary", "plan A"), ("worktree", "plan B")):
        root = tmp_path / folder
        root.mkdir()
        handle_agent_state_blackboard(handler, {
            "action": "update", "root": str(root), "task_id": "task-123", "board_id": "task-123",
            "section": "plan", "content": content,
        })
        assert responses[-1][1]["board_id"] == "task-123"
        assert store.get(scoped_board_id("task", root, "task-123"), "plan")["section"]["content"] == content

    for folder, content in (("primary", "plan A"), ("worktree", "plan B")):
        handle_agent_state_blackboard(handler, {
            "action": "get", "root": str(tmp_path / folder), "task_id": "task-123", "board_id": "task-123",
            "section": "plan",
        })
        status, response = responses[-1]
        assert status == 200 and response["board_id"] == "task-123"
        assert response["section"]["content"] == content


@pytest.mark.parametrize("content", [0, False, [], {}])
def test_blackboard_post_keeps_falsey_canonical_content_untouched(content):
    payload = {"action": "update", "content": content}

    Handler._validate_payload("/api/agent-state/blackboard", payload)
    assert payload["content"] == content
