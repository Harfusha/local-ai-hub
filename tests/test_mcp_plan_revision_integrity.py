"""Plan transport keeps exact revision identities and truthful partial pages."""

from __future__ import annotations

import copy
import json

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.token_accounting import json_tokens


def _wire(action, payload, budget=2048):
    contents, result = mcp_server._mcp_budget_payload("local_ai_coord", {
        "action": action, "response_profile": "minimal", "max_response_tokens": budget,
    }, payload)
    measured = json_tokens({
        "content": [item.model_dump(mode="json", exclude_none=True) for item in contents],
        "structuredContent": result, "isError": False,
    })
    assert measured <= budget
    assert "response_budget" not in result
    return result


@pytest.mark.parametrize("revision,missing", [
    ({"kind": "working", "content_sha256": "b" * 64}, None),
    ({"kind": "working", "content_sha256": "b" * 63}, "content_sha256"),
    ({"kind": "git_commit", "commit": "a" * 40}, None),
    ({"kind": "git_commit", "commit": "a" * 64}, None),
    ({"kind": "git_commit", "commit": "A" * 40}, "commit"),
    ({"kind": "unknown"}, "kind"),
])
def test_plan_revision_validation_retains_exact_source_and_reports_missing_field(revision, missing):
    payload = {
        "success": True, "plan_id": "plan_exact", "file_revision": "c" * 64,
        "rel_path": ".local-ai-hub/plans/plan_exact.plan.json",
        "plan": {"id": "plan_exact", "tasks": {}, "spec_refs": [
            {"path": "docs/spec.md", "revision": revision},
        ]},
    }
    original = copy.deepcopy(payload)
    result = _wire("plan_get", payload)

    assert result["success"] is True
    assert result["plan"] == original["plan"]
    assert result["truncated"] is False
    assert result["complete"] is (missing is None)
    assert result["partial"] is (missing is not None)
    if missing is not None:
        assert result["incomplete_fields"] == [f"plan.spec_refs[0].revision.{missing}"]
        assert "verified revisions" in result["next_action"]
    else:
        assert "incomplete_fields" not in result
    assert payload == original


def test_plan_get_text_result_keeps_full_task_contract():
    payload = {
        "success": True, "plan_id": "plan_exact", "file_revision": "c" * 64,
        "rel_path": ".local-ai-hub/plans/plan_exact.plan.json",
        "plan": {"id": "plan_exact", "tasks": {
            "task_exact": {"title": "Exact task", "acceptance_criteria": ["Keep the contract"]},
        }},
    }
    contents, result = mcp_server._mcp_budget_payload("local_ai_coord", {
        "action": "plan_get", "response_profile": "minimal", "max_response_tokens": 2048,
    }, payload)

    assert json.loads(contents[0].text)["plan"] == result["plan"]


def test_plan_page_omits_optional_detail_without_shortening_identity():
    plans = [{
        "id": f"plan_{number}", "title": f"Plan {number}", "file_revision": "e" * 64,
        "description": "optional description " * 1000,
    } for number in range(2)]
    result = _wire("plan_list", {"success": True, "plans": plans, "offset": 4, "limit": 2}, 512)

    assert result["success"] is True and result["plans"]
    assert result["omitted_fields"] == ["plan descriptions and optional metadata"]
    assert result["partial"] is True and result["complete"] is False
    assert result["count"] == len(result["plans"])
    for row, original in zip(result["plans"], plans):
        assert row == {key: original[key] for key in ("id", "title", "file_revision")}
    assert result["next_offset"] == (4 + result["count"] if result["has_more"] else None)


def test_plan_page_rejects_when_no_complete_entry_fits():
    result = _wire("plan_list", {
        "success": True, "plans": [{"id": "plan_exact", "title": "Exact title " * 40,
                                    "file_revision": "a" * 64}],
    }, 128)

    assert result["success"] is False
    assert result["next_action"] == "request_larger_response_budget"
    assert not result.get("plans")
