import json

import pytest

from local_ai_hub.context_delivery import (
    attach_compiled_context_artifact,
    persist_compiled_context,
    prepare_context_delivery,
)
from local_ai_hub.response_budget import json_tokens


class ArtifactStore:
    def __init__(self, pointer="artifact-1", failure=None):
        self.pointer = pointer
        self.failure = failure
        self.record = None

    def put(self, value, *, kind):
        assert kind == "task-context"
        self.record = json.loads(value)
        if self.failure:
            raise self.failure
        return self.pointer


def compiled(text):
    return {"success": True, "complete": True, "task_context": {
        "success": True, "complete": True, "text": text,
    }}


@pytest.mark.parametrize("text", ["界🙂ž\n" * 2000, '"' * 9000, "\\" * 9000, "\n" * 9000], ids=["unicode", "quotes", "slashes", "newlines"])
def test_escaped_and_unicode_context_truncation_respects_budget(text):
    value = compiled(text)
    value["task_context"]["artifact_id"] = "artifact-1"
    delivered = prepare_context_delivery(value, 512)
    context = delivered["task_context"]
    assert json_tokens(delivered) <= 512
    assert text.startswith(context["text"]) and context["text"] != text
    assert delivered["next_action"] == "read_task_context_artifact"
    assert context["complete"] is False
    assert value["task_context"]["text"] == text


@pytest.mark.parametrize("pointer", [None, "", " spaced", "bad\0id", 17])
def test_invalid_artifact_identity_is_not_published(pointer):
    store = ArtifactStore(pointer)
    value = compiled("evidence")
    with pytest.raises(ValueError):
        persist_compiled_context(store, value["task_context"], root="/repo", coordination_id="c", session_id="s")
    result = attach_compiled_context_artifact(value, store, root="/repo", coordination_id="c", session_id="s")
    assert result["task_context"]["artifact_unavailable"] is True
    assert "task_context_artifact_id" not in result


def test_storage_failure_keeps_omitted_goal_incomplete():
    value = compiled("evidence")
    value["task_context"].update(omitted_sections=["task_goal"], _omitted_task_goal="goal")
    store = ArtifactStore(failure=OSError("unavailable"))
    result = attach_compiled_context_artifact(value, store, root="/repo", coordination_id="c", session_id="s")
    assert store.record["omitted_task_goal"] == "goal"
    assert result["success"] is False and result["complete"] is False
    assert result["next_action"] == "request_smaller_context"
    assert "_omitted_task_goal" not in result["task_context"]


@pytest.mark.parametrize("pointer", ["artifact-1", "界" * 4000, None], ids=["usable", "oversized", "absent"])
def test_metadata_overflow_returns_bounded_explicit_failure(pointer):
    value = compiled("Evidence " * 2000)
    value["task_context"].update(context_id="context-1", metadata="界" * 4000)
    if pointer is not None:
        value["task_context"]["artifact_id"] = pointer
    result = prepare_context_delivery(value, 512)
    assert json_tokens(result) <= 512
    assert result["success"] is False and result["complete"] is False
    assert result["partial"] is True and result["terminal"] is True
    assert result["task_context"]["text"] == ""
    assert result["task_context"]["context_id"] == "context-1"
    assert result["error"] == "compiled context metadata exceeds inline budget"
    assert result["next_action"] == ("read_task_context_artifact" if pointer == "artifact-1" else "request_smaller_context")
    if pointer == "artifact-1":
        assert result["task_context_artifact_id"] == pointer
    elif pointer:
        assert result["task_context"]["artifact_pointer_omitted"] is True
        assert result["identity_omitted"] is True
    assert value["task_context"]["metadata"] == "界" * 4000


@pytest.mark.parametrize("changes,reason", [
    ({"success": 1}, "compiled context requires explicit boolean flags and nested text"),
    ({"artifact_id": " bad"}, "compiled context artifact identity is invalid or inconsistent"),
    ({"artifact_id": "one"}, "compiled context artifact identity is invalid or inconsistent"),
], ids=["invalid-flags", "invalid-pointer", "conflicting-pointers"])
def test_invalid_context_with_oversized_metadata_is_bounded(changes, reason):
    value = compiled("evidence")
    value["task_context"].update(changes, metadata="界" * 4000, context_id="context-1")
    if changes.get("artifact_id") == "one":
        value["task_context_artifact_id"] = "two"
    result = prepare_context_delivery(value, 128)
    assert json_tokens(result) <= 128
    assert result["success"] is False and result["complete"] is False
    assert result["terminal"] is True and result["retryable"] is False
    assert result["validation_error"] == reason
    assert result["next_action"] == "request_smaller_context"
    assert "task_context_artifact_id" not in result
    assert "artifact_id" not in result["task_context"]
    assert result["task_context"]["text"] == ""
    assert value["task_context"]["metadata"] == "界" * 4000
