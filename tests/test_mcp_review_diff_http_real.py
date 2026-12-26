import asyncio
import hashlib
import subprocess
import threading
import time

import mcp.types as mcp_types
import pytest

from local_ai_hub import mcp_server
from local_ai_hub.client import HubClient
from local_ai_hub.operation_contracts import validate_operation_arguments
from tests.test_http_route_operation_acceptance import running_http_hub


def test_ast_mode_is_scoped_to_diff_review():
    assert validate_operation_arguments("local_ai_repo", "review_diff", {"action": "review_diff", "mode": "ast"}) is None
    assert "review_diff" in validate_operation_arguments("local_ai_repo", "search", {"action": "search", "mode": "ast"})


@pytest.mark.parametrize("selection", [{"task": "ast"}, {"mode": "ast"}])
def test_ast_review_supplied_diff_over_mcp_and_http(running_http_hub, tmp_path, monkeypatch, selection):
    base_url, app = running_http_hub
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client._http_port = int(base_url.rsplit(":", 1)[1])
    client.base_url = base_url
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    diff = "diff --git a/example.py b/example.py\n--- a/example.py\n+++ b/example.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"

    async def call():
        request = mcp_types.CallToolRequest(method="tools/call", params=mcp_types.CallToolRequestParams(
            name="local_ai_repo", arguments={"action": "review_diff", "diff": diff, **selection}))
        return (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root

    try:
        result = asyncio.run(call())
        assert not result.isError
        data = result.structuredContent
        assert data["success"] is True, data
        assert data["mode"] == "ast", data
        assert data["changed_files"] == ["example.py"], data
        assert data["diff_facts"]["additions"] == 1
        assert data["diff_facts"]["deletions"] == 1
    finally:
        client.close()


def test_ast_review_scoped_git_and_untracked_file_over_http(running_http_hub, tmp_path, monkeypatch):
    base_url, _ = running_http_hub
    repo = tmp_path / "repo"
    repo.mkdir()
    def git(*args):
        subprocess.run(["git", "-C", str(repo), *args], check=True, timeout=15, capture_output=True)

    git("init", "--quiet")
    (repo / "first.py").write_text("value = 1\n", encoding="utf-8")
    (repo / "second.py").write_text("value = 1\n", encoding="utf-8")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "fixture")
    (repo / "first.py").write_text("value = 2\n", encoding="utf-8")
    (repo / "second.py").write_text("value = 3\n", encoding="utf-8")
    new_file = repo / "new.py"
    new_file.write_text("value = 4\n", encoding="utf-8")
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client._http_port = int(base_url.rsplit(":", 1)[1])
    client.base_url = base_url
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)

    async def review(path):
        request = mcp_types.CallToolRequest(method="tools/call", params=mcp_types.CallToolRequestParams(
            name="local_ai_repo", arguments={"action": "review_diff", "root": str(repo),
                                             "path": path, "mode": "ast"}))
        result = (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root
        assert not result.isError
        return result.structuredContent

    try:
        tracked = asyncio.run(review("first.py"))
        assert tracked["success"] is True, tracked
        assert tracked["changed_files"] == ["first.py"], tracked
        assert tracked["review_scope_complete"] is True, tracked
        raw = client.post("/api/review/diff", {"root": str(repo), "path": "new.py", "mode": "ast", "delivery": "sync"})
        digest = hashlib.sha256(new_file.read_bytes()).hexdigest()
        assert raw["review_source_sha256"] == digest
        from local_ai_hub.mcp_tools_repo import local_ai_repo
        direct = local_ai_repo(action="review_diff", root=str(repo), path="new.py", mode="ast")
        assert direct["review_source_sha256"] == digest
        untracked = asyncio.run(review("new.py"))
        assert untracked["success"] is True, untracked
        assert untracked["changed_files"] == ["new.py"], untracked
        assert "review_source_sha256" in untracked, untracked
        assert untracked["review_source_sha256"] == digest
    finally:
        client.close()


def test_model_review_async_delivery_preserves_instructions(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    calls = []

    def review_stub(payload):
        calls.append(payload.copy())
        return {"success": True, "text": "Synthetic review result"}

    monkeypatch.setattr(app.services, "review_diff", review_stub)
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client._http_port = int(base_url.rsplit(":", 1)[1])
    client.base_url = base_url
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    diff = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x=1\n+x=2\n"

    async def call():
        request = mcp_types.CallToolRequest(method="tools/call", params=mcp_types.CallToolRequestParams(
            name="local_ai_repo", arguments={"action": "review_diff", "diff": diff, "task": "Check races"}))
        return (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root

    try:
        response = asyncio.run(call())
        assert not response.isError
        data = response.structuredContent
        assert data.get("job_id"), data
        result = client.wait_async_job(data["job_id"], 15)
        assert result["state"] == "done", result
        output = client.async_job_result(data["job_id"])
        assert output["result"]["text"] == "Synthetic review result"
        assert len(calls) == 1
        assert calls[0]["diff"] == diff
        assert calls[0]["instructions"] == "Check races"
    finally:
        client.close()


def test_cancel_review_during_diff_never_dispatches_model(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    subprocess.run(["git", "init", "--quiet", str(tmp_path / "repo")], check=True, timeout=15)
    started, release = threading.Event(), threading.Event()
    dispatched = []

    def blocked_diff(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return {"success": True, "diff": "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x=1\n+x=2\n",
                "changed_files": ["a.py"], "untracked_inventory_complete": True}

    monkeypatch.setattr(app.services, "repo_diff", blocked_diff)
    monkeypatch.setattr(app.services, "delegate", lambda *args, **kwargs: dispatched.append(args) or {"success": False})
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client._http_port = int(base_url.rsplit(":", 1)[1])
    client.base_url = base_url
    try:
        submitted = client.post("/api/review/diff", {"root": str(tmp_path / "repo"), "delivery": "async"})
        assert submitted.get("job_id"), submitted
        assert started.wait(10)
        cancelled = client.cancel_async_job(submitted["job_id"])
        assert cancelled["cancel_requested"] is True
        # The durable cancellation callback checks storage at most every 200 ms.
        time.sleep(0.25)
        release.set()
        status = client.wait_async_job(submitted["job_id"], 15)
        assert status["state"] == "cancelled", status
        assert dispatched == []
    finally:
        release.set()
        client.close()


def test_cancel_review_reaches_active_delegate(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    started = threading.Event()
    observed = []

    def blocked_delegate(payload, *, cancel_event):
        started.set()
        observed.append(cancel_event.wait(10))
        return {"success": False, "cancelled": True}

    monkeypatch.setattr(app.services, "delegate", blocked_delegate)
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client._http_port = int(base_url.rsplit(":", 1)[1])
    client.base_url = base_url
    diff = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x=1\n+x=2\n"
    try:
        submitted = client.post("/api/review/diff", {"diff": diff, "delivery": "async"})
        assert submitted.get("job_id"), submitted
        assert started.wait(10), client.async_job_status(submitted["job_id"])
        cancelled = client.cancel_async_job(submitted["job_id"])
        assert cancelled["cancel_requested"] is True
        status = client.wait_async_job(submitted["job_id"], 15)
        assert status["state"] == "cancelled", status
        assert observed == [True]
    finally:
        client.close()
