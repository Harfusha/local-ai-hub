import asyncio
from collections import OrderedDict

import mcp.types as mcp_types

from local_ai_hub import mcp_server


def test_repeated_repository_context_delta_does_not_repeat_body(monkeypatch):
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", OrderedDict())
    marker = "unchanged repository context marker"
    value = {
        "success": True, "context": marker, "request_id": "first",
        "context_id": "ctx-051", "evidence_ids": ["evidence-051"],
    }
    options = {"response_profile": "compact", "reuse_key": "case-051", "max_response_tokens": 800}
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(options)
    try:
        first = mcp_server._context_pack_projection(value)
        mcp_server._CURRENT_RESPONSE_OPTIONS.set({**options, "response_profile": "delta"})
        second = mcp_server._context_pack_projection({**value, "request_id": "second"})
        changed = mcp_server._context_pack_projection({**value, "request_id": "third", "context": "new context"})
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)
    assert marker in str(first)
    assert second["unchanged"] is True
    assert second["request_id"] == "second"
    assert second["context_id"] == "ctx-051"
    assert second["evidence_ids"] == ["evidence-051"]
    assert marker not in str(second)
    assert changed.get("unchanged") is not True
    assert "new context" in str(changed)


def test_repository_tool_returns_delta_through_dispatcher(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", OrderedDict())
    client = mcp_server.HubClient(auto_start=False)
    marker = "stable repository context for case 051"
    calls = []

    def post(path, payload, timeout=None, **kwargs):
        calls.append((path, payload))
        return {"success": True, "context": marker, "context_id": "ctx-051", "evidence_ids": ["e-051"]}

    monkeypatch.setattr(client, "post", post)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    args = {"action": "context", "root": str(tmp_path), "query": "inspect", "mode": "adaptive", "reuse_key": "case-051-dispatch", "max_response_tokens": 800}
    first = mcp_server.local_ai_repo(**args, response_profile="compact")
    second = mcp_server.local_ai_repo(**args, response_profile="delta")
    assert len(calls) == 2
    assert marker in str(first)
    assert second["unchanged"] is True
    assert second["context_id"] == "ctx-051"
    assert second["evidence_ids"] == ["e-051"]
    assert marker not in str(second)


def test_local_delta_decision_is_not_overwritten_by_upstream_flag(monkeypatch):
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", OrderedDict())
    value = {"success": True, "context": "stable", "unchanged": False}
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set({"response_profile": "compact", "reuse_key": "case-051-upstream", "max_response_tokens": 800})
    try:
        mcp_server._context_pack_projection(value)
        mcp_server._CURRENT_RESPONSE_OPTIONS.set({"response_profile": "delta", "reuse_key": "case-051-upstream", "max_response_tokens": 800})
        second = mcp_server._context_pack_projection(value)
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)
    assert second["unchanged"] is True
    assert "stable" not in str(second)


def test_repository_context_delta_at_registered_mcp_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", OrderedDict())
    client = mcp_server.HubClient(auto_start=False)
    marker = "case-051 registered boundary content"
    monkeypatch.setattr(client, "post", lambda *_args, **_kwargs: {
        "success": True, "context": marker, "context_id": "wire-ctx", "evidence_ids": ["wire-evidence"]
    })
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    args = {"action": "context", "root": str(tmp_path), "query": "inspect", "reuse_key": "case-051-wire", "max_response_tokens": 800}

    async def call(profile):
        request = mcp_types.CallToolRequest(method="tools/call", params=mcp_types.CallToolRequestParams(
            name="local_ai_repo", arguments={**args, "response_profile": profile}
        ))
        return (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root

    async def both():
        return await call("compact"), await call("delta")

    first, second = asyncio.run(both())
    assert first.isError is False and second.isError is False
    assert marker in str(first.structuredContent)
    assert second.structuredContent["unchanged"] is True
    assert second.structuredContent["context_id"] == "wire-ctx"
    assert second.structuredContent["evidence_ids"] == ["wire-evidence"]
    assert marker not in str(second.structuredContent)
    assert marker not in str(second.content)


def test_split_changes_continuation_survives_registered_mcp_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    client = mcp_server.HubClient(auto_start=False)
    response = {
        "success": True,
        "mode": "summary",
        "summary": "page 2",
        "artifact_id": "gci-artifact-2",
        "artifact_kind": "change_summary",
        "artifact_status": "complete",
        "artifact_bytes": 4096,
        "observed_change_set_id": "a" * 64,
        "previous_observed_change_set_id": "b" * 64,
        "continuation_token": "c" * 48,
        "continuation_state": "in_progress",
        "continuation_sequence": 2,
        "has_more": True,
        "next_offset": 16,
        "git_visible_observation_complete": False,
        "commit_ready": False,
    }
    monkeypatch.setattr(client, "post", lambda *_args, **_kwargs: response)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    args = {
        "action": "split_changes", "root": str(tmp_path), "mode": "summary",
        "limit": 8, "offset": 8, "reuse_key": "gci-snapshot-page-2",
        "max_response_tokens": 800, "response_profile": "compact",
    }
    request = mcp_types.CallToolRequest(
        method="tools/call",
        params=mcp_types.CallToolRequestParams(name="local_ai_repo", arguments=args),
    )

    result = asyncio.run(
        mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)
    ).root

    assert result.isError is False
    assert result.structuredContent["artifact_id"] == "gci-artifact-2"
    assert result.structuredContent["artifact_kind"] == "change_summary"
    assert result.structuredContent["artifact_status"] == "complete"
    assert result.structuredContent["artifact_bytes"] == 4096
    assert result.structuredContent["observed_change_set_id"] == "a" * 64
    assert result.structuredContent["previous_observed_change_set_id"] == "b" * 64
    assert result.structuredContent["continuation_token"] == "c" * 48
    assert result.structuredContent["continuation_state"] == "in_progress"
    assert result.structuredContent["continuation_sequence"] == 2
    assert result.structuredContent["has_more"] is True
    assert result.structuredContent["next_offset"] == 16
    assert result.structuredContent["git_visible_observation_complete"] is False
    assert result.structuredContent["commit_ready"] is False


def test_split_changes_delta_returns_new_snapshot_after_same_key_revalidation(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", OrderedDict())
    client = mcp_server.HubClient(auto_start=False)
    responses = [
        {
            "success": True, "mode": "summary", "summary": "first snapshot",
            "artifact_id": "gci-artifact-1", "artifact_kind": "change_summary",
            "artifact_status": "complete", "artifact_bytes": 128,
            "observed_change_set_id": "a" * 64,
            "git_visible_observation_complete": True, "commit_ready": True,
        },
        {
            "success": True, "mode": "summary", "summary": "updated snapshot",
            "artifact_id": "gci-artifact-2", "artifact_kind": "change_summary",
            "artifact_status": "complete", "artifact_bytes": 256,
            "observed_change_set_id": "d" * 64,
            "git_visible_observation_complete": True, "commit_ready": True,
        },
    ]
    monkeypatch.setattr(client, "post", lambda *_args, **_kwargs: responses.pop(0))
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    args = {
        "action": "split_changes", "root": str(tmp_path), "mode": "summary",
        "reuse_key": "gci-snapshot-revalidation", "max_response_tokens": 800,
        "response_profile": "delta",
    }

    async def call():
        request = mcp_types.CallToolRequest(
            method="tools/call",
            params=mcp_types.CallToolRequestParams(name="local_ai_repo", arguments=args),
        )
        return (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root

    first, second = asyncio.run(call()), asyncio.run(call())

    assert first.isError is False and second.isError is False
    assert first.structuredContent["observed_change_set_id"] == "a" * 64
    assert second.structuredContent["delta"]["changed"]["observed_change_set_id"] == "d" * 64
    assert second.structuredContent["delta"]["changed"]["artifact_id"] == "gci-artifact-2"
    assert second.structuredContent.get("unchanged") is not True


def test_git_status_delta_returns_updated_worktree_at_registered_mcp_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", OrderedDict())
    client = mcp_server.HubClient(auto_start=False)
    responses = [
        {"success": True, "modified": ["first.py"], "modified_count": 1, "clean": False},
        {"success": True, "modified": ["second.py"], "modified_count": 1, "clean": False},
    ]
    monkeypatch.setattr(client, "get", lambda *_args, **_kwargs: responses.pop(0))
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    args = {
        "action": "git_status", "root": str(tmp_path),
        "reuse_key": "gci-git-status-revalidation", "max_response_tokens": 800,
    }

    async def call(profile):
        request = mcp_types.CallToolRequest(
            method="tools/call",
            params=mcp_types.CallToolRequestParams(
                name="local_ai_repo", arguments={**args, "response_profile": profile}
            ),
        )
        return (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root

    async def both():
        return await call("compact"), await call("delta")

    first, second = asyncio.run(both())

    assert first.isError is False and second.isError is False
    assert first.structuredContent["modified"] == ["first.py"]
    assert second.structuredContent["delta"]["changed"]["modified"] == ["second.py"]
    assert second.structuredContent.get("unchanged") is not True


def test_git_diff_delta_returns_updated_diff_at_registered_mcp_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", OrderedDict())
    client = mcp_server.HubClient(auto_start=False)
    responses = [
        {"success": True, "diff": "first diff", "diff_sha256": "a" * 64,
         "paths": ["first.py"], "stats_complete": True, "paths_complete": True},
        {"success": True, "diff": "second diff", "diff_sha256": "b" * 64,
         "paths": ["second.py"], "stats_complete": True, "paths_complete": True},
    ]
    monkeypatch.setattr(client, "get", lambda *_args, **_kwargs: responses.pop(0))
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    args = {
        "action": "git_diff", "root": str(tmp_path),
        "reuse_key": "gci-git-diff-revalidation", "max_response_tokens": 800,
    }
    async def call(profile):
        request = mcp_types.CallToolRequest(
            method="tools/call",
            params=mcp_types.CallToolRequestParams(
                name="local_ai_repo", arguments={**args, "response_profile": profile}
            ),
        )
        return (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root

    async def both():
        return await call("compact"), await call("delta")

    first, second = asyncio.run(both())

    assert first.isError is False and second.isError is False
    assert first.structuredContent["diff"] == "first diff"
    assert first.structuredContent["paths"] == ["first.py"]
    assert second.structuredContent["delta"]["changed"]["diff"] == "second diff"
    assert second.structuredContent["delta"]["changed"]["paths"] == ["second.py"]
    assert second.structuredContent.get("unchanged") is not True
