from __future__ import annotations

import asyncio

import pytest

from local_ai_hub.client import HubClient
from local_ai_hub import mcp_server


def test_mcp_plan_list_accepts_omitted_unrelated_fields(monkeypatch, tmp_path):
    class FakeClient:
        def coord(self, **kwargs):
            return {"success": True, "plans": []}

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", FakeClient())
    monkeypatch.setattr(mcp_server, "_compact", lambda value, *_args: value)

    content, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_list", "root": str(tmp_path), "extra_fields": ["plans"],
    }))

    assert result["success"] is True, result
    assert result["plans"] == []


def test_mcp_plan_list_returns_partial_page_when_response_budget_is_small(monkeypatch, tmp_path):
    plans = [
        {
            "id": f"plan_{index}", "title": f"Plan {index}", "description": "detail " * 80,
            "lifecycle": "active", "task_count": 2, "file_revision": "a" * 64,
            "rel_path": f".local-ai-hub/plans/plan_{index}.plan.json", "updated_at": 1.0,
        }
        for index in range(50)
    ]

    class FakeClient:
        def coord(self, **kwargs):
            assert kwargs["action"] == "plan_list"
            offset = kwargs.get("offset", 0)
            limit = kwargs.get("limit", len(plans))
            page = plans[offset:offset + limit]
            has_more = offset + len(page) < len(plans)
            return {
                "success": True, "root": str(tmp_path), "plans": page, "count": len(page),
                "offset": offset, "limit": limit, "has_more": has_more,
                "next_offset": offset + len(page) if has_more else None,
                "partial": has_more, "complete": not has_more,
            }

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", FakeClient())
    content, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_list", "root": str(tmp_path), "limit": 50,
        "max_response_tokens": 1024, "response_profile": "minimal",
    }))

    assert result["success"] is True, result
    assert result["plans"]
    assert result["partial"] is True and result["has_more"] is True, result
    assert result["next_offset"] == len(result["plans"])
    assert "response_budget" not in result
    assert mcp_server.json_tokens({
        "content": [item.model_dump(mode="json", exclude_none=True) for item in content],
        "structuredContent": result,
        "isError": False,
    }) <= 1024
    first_ids = {plan["id"] for plan in result["plans"]}

    _, next_page = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_list", "root": str(tmp_path), "limit": 50,
        "offset": result["next_offset"], "max_response_tokens": 1024,
        "response_profile": "minimal",
    }))
    assert next_page["success"] is True, next_page
    assert next_page["plans"]
    assert not (first_ids & {plan["id"] for plan in next_page["plans"]})


def test_mcp_plan_list_forwards_offset(monkeypatch, tmp_path):
    forwarded = {}

    class FakeClient:
        def coord(self, **kwargs):
            forwarded.update(kwargs)
            return {"success": True, "plans": [], "count": 0, "offset": 4, "limit": 5,
                    "has_more": False, "partial": False, "complete": True}

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", FakeClient())
    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_list", "root": str(tmp_path), "limit": 5, "offset": 4,
    }))

    assert result["success"] is True, result
    assert forwarded["offset"] == 4


def test_mcp_plan_get_marks_incomplete_spec_revisions_partial(monkeypatch, tmp_path):
    plan = {
        "id": "plan_incomplete",
        "title": "Incomplete plan projection",
        "description": "",
        "lifecycle": "active",
        "schema_version": 1,
        "default_target_ref": "refs/heads/master",
        "spec_refs": [{
            "path": "docs/valid-spec.md",
            "revision": {"kind": "working", "content_sha256": "b" * 64},
        }],
        "tasks": {
            "task_a": {
                "title": "Task",
                "kind": "analysis",
                "work_status": "in_progress",
                "spec_refs": [
                    {"path": "docs/spec.md", "revision": {"kind": "working"}},
                    {"path": "docs/commit-spec.md", "revision": {"kind": "git_commit"}},
                    {"path": "docs/unknown-spec.md", "revision": {"kind": "unknown"}},
                ],
            },
        },
    }

    class FakeClient:
        def coord(self, **kwargs):
            assert kwargs["action"] == "plan_get"
            return {
                "success": True,
                "plan": plan,
                "plan_id": plan["id"],
                "file_revision": "a" * 64,
                "rel_path": ".local-ai-hub/plans/plan_incomplete.plan.json",
            }

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", FakeClient())
    monkeypatch.setattr(mcp_server, "_compact", lambda value, *_args: value)
    from local_ai_hub.mcp_tools_coord import local_ai_coord as coord_impl
    direct = coord_impl(action="plan_get", root=str(tmp_path), plan_id=plan["id"])
    assert direct["success"] is True, direct
    assert direct["plan"]["spec_refs"][0]["revision"]["content_sha256"] == "b" * 64
    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_get", "root": str(tmp_path), "plan_id": plan["id"],
    }))

    assert result["success"] is True, result
    assert result["partial"] is True, result
    assert result["complete"] is False, result
    assert result["truncated"] is False, result
    assert result["incomplete_fields"] == [
        "tasks.task_a.spec_refs[0].revision.content_sha256",
        "tasks.task_a.spec_refs[1].revision.commit",
        "tasks.task_a.spec_refs[2].revision.kind",
    ], result
    assert "omitted_fields" not in result, result
    assert "verified revisions" in result["next_action"], result
    assert result["plan"]["spec_refs"][0]["revision"]["content_sha256"] == "b" * 64

    invalid = coord_impl(action="plan_get", root=str(tmp_path), plan_id=plan["id"], reason="")
    assert invalid["status_code"] == 400
    assert "reason is not valid" in invalid["error"]


@pytest.mark.parametrize("value", [None, []])
def test_mcp_plan_list_rejects_unrelated_acceptance_metadata(monkeypatch, tmp_path, value):
    forwarded = {}

    class FakeClient:
        def coord(self, **kwargs):
            forwarded.update(kwargs)
            return {"success": True, "plans": []}

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", FakeClient())
    monkeypatch.setattr(mcp_server, "_compact", lambda payload, *_args: payload)
    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_list", "root": str(tmp_path), "acceptance_criteria": value,
    }))

    assert result["success"] is False, result
    assert result["status_code"] == 400, result
    assert forwarded == {}


@pytest.mark.parametrize("criteria", [["The clarification persists across sessions"], []])
def test_mcp_reconcile_steering_forwards_explicit_acceptance_criteria(monkeypatch, tmp_path, criteria):
    forwarded = {}

    class FakeClient:
        def coord(self, **kwargs):
            forwarded.update(kwargs)
            return {"success": True}

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", FakeClient())
    monkeypatch.setattr(mcp_server, "_compact", lambda payload, *_args: payload)
    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_reconcile_steering", "root": str(tmp_path),
        "task_id": "task-1", "steering_id": "steer-1", "acceptance_criteria": criteria,
    }))

    assert result.get("error") is None
    assert result["success"] is True, result
    assert forwarded["acceptance_criteria"] == criteria


def test_plan_coord_tool_does_not_expose_changed_paths():
    import inspect

    assert "changed_paths" not in inspect.signature(mcp_server.local_ai_coord).parameters


def test_plan_action_still_rejects_other_unrelated_arguments(monkeypatch, tmp_path):
    class FakeClient:
        def coord(self, **_kwargs):  # pragma: no cover - contract must reject first
            raise AssertionError("invalid plan arguments reached the client")

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", FakeClient())

    result = mcp_server.local_ai_coord(
        action="plan_list",
        root=str(tmp_path),
        id="not-a-plan-list-field",
    )

    assert result["success"] is False
    assert "id" in result["error"]


def test_hub_client_rejects_changed_paths_before_plan_transport(monkeypatch, tmp_path):
    client = HubClient(auto_start=False)
    forwarded = {}

    def fake_post(path, payload):
        forwarded.update(path=path, payload=payload)
        return {"success": True, "plans": []}

    monkeypatch.setattr(client, "post", fake_post)

    result = client.coord(
        action="plan_list",
        root=str(tmp_path),
        changed_paths=["src/changed.py"],
    )

    assert result["success"] is False
    assert "changed_paths" in result["error"]
    assert forwarded == {}


def test_plan_http_route_discards_changed_paths_transport_metadata(tmp_path):
    from types import SimpleNamespace

    from local_ai_hub.http_post_repository_analysis import handle_post_plan

    class Handler:
        response = None

        def _send(self, status, payload):
            self.response = (status, payload)

    handler = Handler()
    handled = handle_post_plan(
        handler,
        {"root": str(tmp_path), "changed_paths": ["src/changed.py"]},
        "/api/coord/plan_list",
        SimpleNamespace(services=SimpleNamespace(plan_list=lambda **_kwargs: {"success": True})),
    )

    assert handled is True
    assert handler.response == (200, {"success": True})


def test_plan_edit_small_budget_reports_applied_mutation(monkeypatch, tmp_path):
    calls = []

    class FakeClient:
        def coord(self, **kwargs):
            calls.append(kwargs)
            return {"success": True, "file_revision": "a" * 64,
                    "plan_id": "plan-a", "task_id": "task-1",
                    "no_op": False,
                    "task": {"description": "long " * 500}}

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", FakeClient())
    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_task_edit", "root": str(tmp_path), "plan_id": "plan-a",
        "task_id": "task-1", "task_data": {"description": "updated"},
        "expected_revision": "b" * 64, "idempotency_key": "test-edit",
        "max_response_tokens": 512, "response_profile": "compact",
    }))
    assert len(calls) == 1
    assert result.get("mutation_applied") is True, result


def test_plan_edit_failure_does_not_claim_mutation(monkeypatch, tmp_path):
    class FakeClient:
        def coord(self, **kwargs):
            return {"success": False, "error": "revision conflict", "mutation_applied": False}

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", FakeClient())
    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_task_edit", "root": str(tmp_path), "plan_id": "plan-a",
        "task_id": "task-1", "task_data": {"description": "updated"},
        "expected_revision": "b" * 64, "max_response_tokens": 256,
    }))
    assert result["success"] is False
    assert result.get("mutation_applied") is not True


def test_plan_edit_small_budget_tracks_real_file_write(monkeypatch, tmp_path):
    from local_ai_hub.services import LocalAIServices

    root = tmp_path / "repo"
    root.mkdir()
    services = LocalAIServices.__new__(LocalAIServices)
    services.config = {"server": {"state_dir": str(tmp_path / "state")},
                       "security": {"allowed_roots": [str(root)]}}
    assert services.plan_init(root=str(root))["success"]
    created = services.plan_create(root=str(root),  plan_id="plan_release", title="Release")

    class Client:
        def coord(self, action, **kwargs):
            assert action == "plan_task_edit"
            return services.plan_task_edit(**kwargs)

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", Client())
    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_task_edit", "root": str(root), "plan_id": "plan_release",
        "task_id": "task_parser", "task_data": {"title": "Parser", "description": "long " * 500},
        "expected_revision": created["file_revision"], "idempotency_key": "test-real-edit",
        "max_response_tokens": 512, "response_profile": "compact",
    }))
    assert result.get("mutation_applied") is True, result
    plan = services.plan_get(root=str(root),  plan_id="plan_release")
    assert plan["plan"]["tasks"]["task_parser"]["description"] == "long " * 500


def test_plan_task_edit_stale_revision_does_not_write(monkeypatch, tmp_path):
    from local_ai_hub.services import LocalAIServices

    root = tmp_path / "repo"
    root.mkdir()
    services = LocalAIServices.__new__(LocalAIServices)
    services.config = {"server": {"state_dir": str(tmp_path / "state")},
                       "security": {"allowed_roots": [str(root)]}}
    assert services.plan_init(root=str(root))["success"]
    created = services.plan_create(root=str(root),  plan_id="plan_cas", title="CAS")

    first = services.plan_task_edit(
        root=str(root),  plan_id="plan_cas", task_id="task_parser",
        task_data={"title": "Accepted"}, expected_revision=created["file_revision"],
        idempotency_key="cas-first",
    )
    assert first["success"] is True, first

    class Client:
        def coord(self, action, **kwargs):
            assert action == "plan_task_edit"
            return services.plan_task_edit(**kwargs)

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", Client())
    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_task_edit", "root": str(root), "plan_id": "plan_cas",
        "task_id": "task_parser", "task_data": {"title": "Stale write"},
        "expected_revision": created["file_revision"],
        "idempotency_key": "cas-stale", "max_response_tokens": 512,
    }))

    assert result["success"] is False
    assert result.get("mutation_applied") is not True
    persisted = services.plan_get(root=str(root),  plan_id="plan_cas")
    assert persisted["file_revision"] == first["file_revision"]
    assert persisted["plan"]["tasks"]["task_parser"]["title"] == "Accepted"
