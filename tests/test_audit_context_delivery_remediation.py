from __future__ import annotations

import pytest


def test_inline_context_uses_remaining_budget_for_text():
    from local_ai_hub.context_delivery import prepare_context_delivery
    from local_ai_hub.response_budget import json_tokens

    text = "Selected source evidence.\n" * 800
    assert 8192 // 6 < json_tokens(text) < 7000
    payload = {"success": True, "complete": True, "task_context": {
        "success": True, "complete": True, "text": text,
    }}
    delivered = prepare_context_delivery(payload, 8192)
    assert delivered["task_context"]["text"] == text
    assert delivered["task_context"]["complete"] is True


def test_nested_decisions_and_repository_identity_survive_payload_deduplication():
    from local_ai_hub.context_delivery import prepare_context_delivery
    identity = {"root": "/project", "task_id": "task"}
    original = {"success": True, "complete": True, "task_context": {
        "success": True, "complete": True, "text": "Compiled evidence.",
        "agent_state": {"success": True, "context": identity, "memories": ["large duplicate"]},
        "repository": {"success": False, "degraded": True, "error": "optional backend unavailable", "files": ["large duplicate"]},
    }}
    result = prepare_context_delivery(original, 3200)
    assert result["task_context"]["agent_state"] == {"success": True, "context": identity}
    assert result["task_context"]["repository"] == {
        "success": False, "degraded": True, "error": "optional backend unavailable",
    }
    assert result["task_context"]["text"] == "Compiled evidence."
    assert original["task_context"]["repository"]["files"] == ["large duplicate"]


@pytest.mark.parametrize("section", [{}, {"files": []}, None])
def test_empty_or_nonmapping_repository_does_not_create_diagnostic_payload(section):
    from local_ai_hub.context_delivery import prepare_context_delivery
    result = prepare_context_delivery({"task_context": {
        "success": True, "complete": True, "text": "Evidence", "repository": section,
    }}, 3200)
    assert "repository" not in result["task_context"]


def project(payload, budget=3200):
    import local_ai_hub.mcp_server as module
    token = module._CURRENT_RESPONSE_OPTIONS.set({"tool": "local_ai_repo", "action": "context",
        "max_response_tokens": budget, "response_profile": "compact"})
    try:
        return module._context_pack_projection(payload)
    finally:
        module._CURRENT_RESPONSE_OPTIONS.reset(token)


def test_large_context_has_an_exact_artifact_recovery_path_without_false_completeness():
    result = project({"success": True, "guarded": True, "context_id": "repository-context",
        "task_context_artifact_id": "fixture-full-context",
        "task_context": {"success": True, "complete": True, "partial": False,
            "task_id": "task", "context_id": "compiled-context", "etag": "version",
            "artifact_id": "fixture-full-context", "text": "task evidence scope identity\n" * 800}})
    assert result.get("error") != "max_response_tokens too small"
    assert result["task_context_artifact_id"] == "fixture-full-context"
    assert result["next_action"] == "read_task_context_artifact"
    assert result["success"] is False and result["complete"] is False
    assert result["task_context"]["complete"] is False
    assert result["task_context"]["partial"] is True


@pytest.mark.parametrize("context", [
    {"success": "true", "complete": True, "text": "invalid"},
    {"success": True, "complete": 1, "text": "invalid"},
    {"success": True, "complete": True},
])
def test_compiled_context_requires_exact_flags_and_nested_text(context):
    result = project({"success": True, "guarded": True, "text": "top-level substitute", "task_context": context})
    assert result["success"] is False
    assert result["complete"] is False
    assert result["task_context"]["success"] is False


def test_small_valid_compiled_context_keeps_exact_text_and_success():
    context = {"success": True, "complete": True, "text": "Exact useful compiled context.",
               "task_id": "task", "context_id": "compiled-context"}
    result = project({"success": True, "guarded": True, "task_context": context})
    assert result["success"] is True
    assert result["task_context"]["text"] == context["text"]
    assert result["task_context"]["complete"] is True


def test_context_delivery_allocates_remaining_budget_to_useful_text():
    from local_ai_hub.context_delivery import prepare_context_delivery
    from local_ai_hub.response_budget import json_tokens

    budget = 3200
    value = {
        "success": True,
        "complete": True,
        "task_context": {
            "success": True,
            "complete": True,
            "text": "useful evidence " * 12000,
            "task_id": "task",
        },
    }

    result = prepare_context_delivery(value, budget)

    assert json_tokens(result["task_context"]["text"]) > budget // 6
    assert json_tokens(result) <= budget


@pytest.mark.parametrize("pack_key", ["context_pack", "adaptive_context_pack"])
def test_guarded_nested_context_preserves_existing_source_provenance(pack_key):
    evidence = {
        "evidence_id": "fixture-evidence",
        "source": "indexed",
        "path": "src/example.py",
        "start_line": 12,
        "end_line": 18,
        "file_sha256": "a" * 64,
    }
    value = {
        "success": True, "guarded": True,
        pack_key: {
            "success": True, "context_id": "fixture-context",
            "repo_revision": "fixture-revision",
            "evidence": [{**evidence, "text": "SOURCE_BODY_MUST_NOT_BE_INLINE",
                          "raw_model_output": "RAW_MUST_NOT_BE_INLINE"}],
        },
    }
    result = project(value, budget=3200)
    assert result["success"] is True
    assert result[pack_key]["evidence"] == [evidence]
    assert result["provenance"]["evidence_ids"] == ["fixture-evidence"]
    assert result["repo_revision"] == "fixture-revision"
