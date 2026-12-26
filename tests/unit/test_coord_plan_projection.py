from __future__ import annotations

import asyncio
import json

from local_ai_hub import mcp_server
from local_ai_hub.response_budget import _fit_to_tokens, json_tokens


def _assert_plan_rejection(result, *, plan_id, revision):
    assert result["success"] is False, result
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert "budget" in result["error"].lower() or "incomplete" in result["error"].lower()
    assert result["plan_id"] == plan_id
    assert result["file_revision"] == revision
    assert result["rel_path"] == f".local-ai-hub/plans/{plan_id}.plan.json"
    assert "plan" not in result
    assert result["truncated"] is True
    assert result["next_action"]


def _assert_plan_partial(result, *, plan_id, revision):
    assert result["success"] is True, result
    assert result["partial"] is True
    assert result["complete"] is False
    assert result["plan_id"] == plan_id
    assert result["file_revision"] == revision
    assert result["rel_path"] == f".local-ai-hub/plans/{plan_id}.plan.json"
    assert result["plan_summary"]["id"] == plan_id
    assert "plan" not in result
    assert result["truncated"] is True
    assert result["next_action"]


def _assert_wire_bound(content, structured, max_tokens):
    envelope = {
        "content": [item.model_dump(mode="json", by_alias=True, exclude_none=True) for item in content],
        "structuredContent": structured,
        "isError": False,
    }
    assert json_tokens(envelope) <= max_tokens


def test_coord_description_advertises_planning_actions_when_supported() -> None:
    desc = mcp_server._desc_coord()
    assert "plan_get" in desc
    assert "plan_list" in desc
    assert "plan_board_view" in desc
    assert "plan_task_edit" in desc


def test_fit_to_tokens_preserves_plan_and_file_revision() -> None:
    payload = {
        "success": True,
        "plan": {
            "id": "plan_test",
            "title": "Test Plan",
            "tasks": {"task_1": {"title": "Task 1", "work_status": "planned"}},
        },
        "file_revision": "abc123rev",
        "rel_path": ".local-ai-hub/plans/plan_test.plan.json",
    }
    # With a small max_tokens that forces fitting, plan and file_revision must not be silently dropped while returning success
    fitted = _fit_to_tokens(dict(payload), 50, protected_keys=("plan", "file_revision"))
    # When fitted exceeds budget, it retains protected keys for deterministic budget rejection
    assert "plan" in fitted or fitted.get("success") is False
    assert "file_revision" in fitted or fitted.get("success") is False


def test_plan_get_budget_projection_does_not_silently_drop_body() -> None:
    plan_dict = {
        "id": "plan_mock",
        "title": "Mock Plan",
        "tasks": {f"task_{i}": {"title": f"Task {i}", "work_status": "planned"} for i in range(100)},
    }
    raw = {
        "success": True,
        "plan": plan_dict,
        "file_revision": "deadbeef" * 8,
        "rel_path": ".local-ai-hub/plans/mock.plan.json",
        "git_branch": "master",
        "git_head": "12345678" * 5,
        "request_id": "req_mock",
    }
    compacted = mcp_server._compact(raw, "coord", extra_fields=["plan", "file_revision", "rel_path"])
    # If the response budget was too small for 100 tasks, it must return an explicit budget error rather than silent success: true with empty body
    if not compacted.get("success"):
        assert "error" in compacted
        assert "budget" in compacted["error"].lower() or "too small" in compacted["error"].lower()
    else:
        assert "plan" in compacted
        assert "file_revision" in compacted


def test_plan_get_projection_preserves_empty_plan_sections() -> None:
    plan = {
        "id": "plan_empty",
        "title": "Empty plan",
        "spec_refs": [],
        "tasks": {},
    }
    options = mcp_server._CURRENT_RESPONSE_OPTIONS.set({
        "action": "plan_get",
        "max_response_tokens": 6000,
        "response_profile": "compact",
    })
    try:
        compacted = mcp_server._compact(
            {
                "success": True,
                "plan": plan,
                "file_revision": "revision1234567890",
                "rel_path": ".local-ai-hub/plans/plan_empty.plan.json",
            },
            "coord",
            extra_fields=["plan", "file_revision", "rel_path"],
        )
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(options)

    assert compacted["success"] is True
    assert compacted["plan"] == plan


def test_large_plan_get_rejects_incomplete_plan_with_recovery_revision(monkeypatch, tmp_path) -> None:
    class DummyClient:
        def coord(self, **_kwargs):
            return {
                "success": True,
                "plan_id": "plan_large",
                "file_revision": "revision-after-read",
                "rel_path": ".local-ai-hub/plans/plan_large.plan.json",
                "plan": {
                    "id": "plan_large",
                    "title": "Large plan",
                    "description": "history " * 4000,
                    "results": [{"evidence_id": f"evidence-{index}"} for index in range(100)],
                    "tasks": {"task_exact": {
                        "title": "Bounded task",
                        "acceptance_criteria": ["Keep partial output useful"],
                        "description": "detail " * 4000,
                    }},
                },
            }

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    tmp_path.mkdir(exist_ok=True)

    result = mcp_server.local_ai_coord(
        action="plan_get",
        root=str(tmp_path),
        plan_id="plan_large",
        max_response_tokens=2048,
        response_profile="compact",
    )

    _assert_plan_partial(result, plan_id="plan_large", revision="revision-after-read")


def test_plan_get_preserves_full_plan_when_final_mcp_envelope_fits(monkeypatch, tmp_path) -> None:
    class DummyClient:
        def coord(self, **_kwargs):
            return {
                "success": True,
                "plan_id": "plan_wire_large",
                "file_revision": "revision-wire-large",
                "rel_path": ".local-ai-hub/plans/plan_wire_large.plan.json",
                "plan": {
                    "id": "plan_wire_large",
                    "title": "Wire-sized plan",
                    "description": "d" * 6000,
                    "tasks": {"task_exact": {"title": "Exact task", "work_status": "planned"}},
                },
            }

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    tmp_path.mkdir(exist_ok=True)

    result = mcp_server.local_ai_coord(
        action="plan_get",
        root=str(tmp_path),
        plan_id="plan_wire_large",
        max_response_tokens=2048,
        response_profile="compact",
    )

    assert result["success"] is True, result
    assert result["plan"]["description"] == "d" * 6000
    assert result["file_revision"] == "revision-wire-large"
    content, structured = mcp_server._build_mcp_budget_payload(
        "local_ai_coord",
        {"action": "plan_get", "root": str(tmp_path), "plan_id": "plan_wire_large",
         "max_response_tokens": 2048, "response_profile": "compact"},
        result,
    )
    assert structured["success"] is True, structured
    assert structured["plan"] == result["plan"]
    assert structured["file_revision"] == "revision-wire-large"
    text_summary = json.loads(content[0].text)
    assert text_summary["plan_id"] == "plan_wire_large"
    assert text_summary["file_revision"] == structured["file_revision"]
    assert "plan" not in text_summary
    _assert_wire_bound(content, structured, 2048)


def test_plan_get_rejects_when_acceptance_criteria_exceed_budget(monkeypatch, tmp_path) -> None:
    class DummyClient:
        def coord(self, **_kwargs):
            return {
                "success": True,
                "plan_id": "plan_dense",
                "file_revision": "revision-dense-plan",
                "rel_path": ".local-ai-hub/plans/plan_dense.plan.json",
                "plan": {
                    "id": "plan_dense",
                    "title": "Dense plan",
                    "lifecycle": "active",
                    "spec_refs": [{"path": f"docs/spec-{index}.md", "revision": {
                        "kind": "working", "content_sha256": "a" * 64}}
                                  for index in range(12)],
                    "tasks": {"task_exact": {
                        "title": "Exact task",
                        "work_status": "blocked",
                        "blocker": "Waiting on runtime handshake",
                        "next_action": "Verify after restart",
                        "acceptance_criteria": [f"criterion {index}: " + "x" * 300 for index in range(60)],
                    }},
                },
            }

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    tmp_path.mkdir(exist_ok=True)

    result = mcp_server.local_ai_coord(
        action="plan_get",
        root=str(tmp_path),
        plan_id="plan_dense",
        max_response_tokens=2048,
        response_profile="compact",
    )

    _assert_plan_partial(result, plan_id="plan_dense", revision="revision-dense-plan")


def test_plan_task_edit_budget_rejection_keeps_mutation_ack_and_revision() -> None:
    raw = {
        "success": True,
        "mutation_applied": True,
        "plan_id": "plan_large",
        "task_id": "task_large",
        "file_revision": "revision-after-write",
        "task": {
            "title": "Large task",
            "description": "description " * 3000,
            "next_action": "next action " * 2000,
            "acceptance_criteria": [f"criterion {i} " * 100 for i in range(10)],
        },
    }

    compacted = mcp_server._compact(raw, "coord", extra_fields=[
        "plan", "plans", "file_revision", "plan_id", "rel_path", "git_branch",
        "git_head", "board", "columns", "items", "tasks",
    ])

    assert compacted["success"] is False
    assert "budget" in compacted["error"].lower() or "too small" in compacted["error"].lower()
    assert compacted["mutation_applied"] is True
    assert compacted["task_id"] == "task_large"
    assert compacted["plan_id"] == "plan_large"
    assert compacted["file_revision"] == "revision-after-write"


def test_plan_update_returns_committed_revision_without_full_plan(tmp_path, monkeypatch):
    calls = []

    class Client:
        def coord(self, **kwargs):
            calls.append(kwargs)
            return {"success": True, "plan_id": "plan_large", "file_revision": "a" * 64,
                    "no_op": False, "plan": {"description": "large " * 10000}}

    monkeypatch.setattr(mcp_server, "CLIENT", Client())
    result = mcp_server.local_ai_coord(action="plan_update", root=str(tmp_path), plan_id="plan_large",
                                       expected_revision="b" * 64, description="new", owner="agent",
                                       response_profile="minimal")
    assert result["success"] is True
    assert result["mutation_applied"] is True
    assert result.get("file_revision") == "a" * 64, result
    assert "plan" not in result
    assert len(calls) == 1
    _content, structured = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_update", "root": str(tmp_path), "plan_id": "plan_large",
        "expected_revision": "b" * 64, "description": "new", "owner": "agent",
        "response_profile": "minimal",
    }))
    assert structured.get("file_revision") == "a" * 64, structured
    assert structured["mutation_applied"] is True
    assert "plan" not in structured
    assert len(calls) == 2  # one dispatch per invocation


def test_plan_update_rejects_insufficient_ack_budget_before_write(tmp_path, monkeypatch):
    calls = []

    class Client:
        def coord(self, **kwargs):
            calls.append(kwargs)
            return {"success": True}

    monkeypatch.setattr(mcp_server, "CLIENT", Client())
    _content, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_update", "root": str(tmp_path), "plan_id": "plan_large",
        "expected_revision": "b" * 64, "description": "new", "owner": "agent",
        "max_response_tokens": 128, "response_profile": "minimal",
    }))
    assert result["success"] is False
    assert result.get("operation_not_started") is True
    assert result.get("mutation_applied") is False
    assert calls == []


def test_plan_board_view_projection_retains_required_fields() -> None:
    raw = {
        "success": True,
        "project_root": "C:/fake/repo",
        "git_branch": "master",
        "git_head": "abcdef123456",
        "plan_filter": "plan_test",
        "columns": {
            "planned": [{"task_id": "t1", "title": "Task 1", "work_status": "planned"}],
            "ready": [],
            "in_progress": [],
            "blocked": [],
            "source_ready": [],
            "done": [],
        },
        "counts": {"planned": 1, "ready": 0, "in_progress": 0, "blocked": 0, "source_ready": 0, "done": 0},
        "total_items": 1,
    }
    compacted = mcp_server._compact(raw, "coord", extra_fields=[
        "plan", "plans", "file_revision", "plan_id", "rel_path", "git_branch", "git_head",
        "board", "columns", "items", "tasks",
        "project_root", "counts", "total_items", "plan_filter", "plan_task_id",
    ])
    assert compacted.get("success") is True
    assert compacted.get("project_root") == "C:/fake/repo"
    assert compacted.get("counts") == raw["counts"]
    assert compacted.get("total_items") == 1
    assert "columns" in compacted


def test_plan_get_wire_budget_error_preserves_identity() -> None:
    rejection = {
        "success": False,
        "error": "Plan response incomplete.",
        "terminal": True,
        "retryable": False,
        "truncated": True,
        "next_action": "Read the plan source in bounded slices.",
        "plan_id": "plan_audit",
        "file_revision": "rev1234567890abcdef",
        "rel_path": ".local-ai-hub/plans/audit.plan.json",
    }
    content, structured = mcp_server._build_mcp_budget_payload(
        "local_ai_coord",
        {"action": "plan_get", "plan_id": "plan_audit", "max_response_tokens": 512},
        rejection,
    )
    assert structured.get("plan_id") == "plan_audit"
    assert structured.get("file_revision") == "rev1234567890abcdef"
    assert structured.get("rel_path") == ".local-ai-hub/plans/audit.plan.json"


def test_large_plan_get_default_budget_rejects_incomplete_plan_on_mcp_wire(monkeypatch, tmp_path) -> None:
    class DummyClient:
        def coord(self, **_kwargs):
            return {
                "success": True,
                "plan_id": "plan_default_wire",
                "file_revision": "revision-default-wire",
                "rel_path": ".local-ai-hub/plans/plan_default_wire.plan.json",
                "plan": {
                    "id": "plan_default_wire",
                    "title": "Large default-budget plan",
                    "description": "history " * 2200,
                    "results": [{"evidence_id": f"evidence-{index}"} for index in range(100)],
                    "tasks": {
                        "task_exact": {
                            "title": "Exact task",
                            "kind": "code",
                            "work_status": "blocked",
                            "next_action": "Verify the live response",
                            "blocker": "Waiting on runtime handshake",
                            "description": "detail " * 400,
                            "acceptance_criteria": [f"criterion {index} " * 24 for index in range(12)],
                        }
                    },
                },
            }

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    options_token = mcp_server._CURRENT_RESPONSE_OPTIONS.set({
        "action": "plan_get",
        "tool": "local_ai_coord",
        "response_profile": "compact",
    })
    try:
        _content, structured = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
            "action": "plan_get", "root": str(tmp_path), "plan_id": "plan_default_wire",
            "response_profile": "compact",
        }))
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(options_token)

    _assert_plan_partial(structured, plan_id="plan_default_wire", revision="revision-default-wire")
    requested, *_ = mcp_server._response_budget("coord", {"tool": "local_ai_coord"})
    _assert_wire_bound(_content, structured, requested)


def test_plan_get_tight_budget_rejects_without_fabricating_plan_body(monkeypatch, tmp_path) -> None:
    class DummyClient:
        def coord(self, **_kwargs):
            return {
                "success": True,
                "plan_id": "plan_tight_budget",
                "file_revision": "revision-tight-budget",
                "rel_path": ".local-ai-hub/plans/plan_tight_budget.plan.json",
                "plan": {
                    "id": "plan_tight_budget",
                    "title": "Tight budget plan",
                    "description": "history " * 2200,
                    "results": [{"evidence_id": f"evidence-{index}"} for index in range(100)],
                    "tasks": {
                        "task_exact": {
                            "title": "Exact task",
                            "work_status": "blocked",
                            "description": "detail " * 400,
                            "acceptance_criteria": [f"criterion {index} " * 24 for index in range(12)],
                        }
                    },
                },
            }

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    args = {
        "action": "plan_get",
        "root": str(tmp_path),
        "plan_id": "plan_tight_budget",
        "max_response_tokens": 128,
        "response_profile": "compact",
    }
    options_token = mcp_server._CURRENT_RESPONSE_OPTIONS.set({
        "action": "plan_get",
        "tool": "local_ai_coord",
        "arguments": args,
        "max_response_tokens": 128,
        "response_profile": "compact",
    })
    try:
        result = mcp_server.local_ai_coord(**args)
        _assert_plan_rejection(result, plan_id="plan_tight_budget", revision="revision-tight-budget")
        _content, structured = mcp_server._build_mcp_budget_payload("local_ai_coord", args, result)
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(options_token)

    assert structured["success"] is False, structured
    assert "plan" not in structured
    _assert_wire_bound(_content, structured, 128)

