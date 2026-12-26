import asyncio
from urllib.parse import urlsplit

import pytest

from local_ai_hub import app_runtime, mcp_server
from local_ai_hub.client import HubClient
from test_http_post_repository_analysis_baseline import _post, public_http_hub


@pytest.fixture(autouse=True)
def disable_model_prewarm(monkeypatch):
    monkeypatch.setattr(app_runtime, "_wait_for_prewarm_backend", lambda *args: False)


@pytest.fixture(autouse=True)
def configured_synthetic_text_route(public_http_hub, monkeypatch):
    from local_ai_hub.features import FeatureSet

    _, app, _ = public_http_hub
    monkeypatch.setitem(app.config, "ollama", {"enabled": True})
    monkeypatch.setitem(app.config, "models", {"general": "fixture:3b", "fast_code": "fixture:3b"})
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(app.config))


def test_plain_reason_does_not_require_a_journal(public_http_hub, monkeypatch, mcp_diagnostics_enabled):
    url, app, root = public_http_hub
    claims, calls = [], []

    def unavailable(*args, **kwargs):
        claims.append(True)
        raise OSError("journal unavailable")

    def reason(payload, *, cancel_event=None):
        calls.append(payload["problem"])
        return {"success": True, "text": "19"}

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    monkeypatch.setattr(app.services, "reason", reason)
    client = HubClient(config_path=str(root / "config.toml"), auto_start=False)
    client.base_url = url
    client._http_port = urlsplit(url).port
    result = client.request("/api/reason", {"problem": "7+12"})
    assert result["text"] == "19"
    assert calls == ["7+12"] and not claims

    status, result = _post(url, "/api/reason", {"problem": "7+12"})
    assert status == 200 and result["text"] == "19"
    assert len(calls) == 2 and not claims

    # The MCP reason adapter supplies these fields even when they are empty.
    result = client.request("/api/reason", {
        "problem": "7+12", "context": "", "delivery": "sync",
        "latency_budget_ms": None, "model": None, "operation": "reason",
        "changed_paths": [], "repository_revision": None, "root": str(root),
        "workspace": None, "evidence_ids": [],
    })
    assert result.get("text") == "19" and len(calls) == 3 and not claims, result

    monkeypatch.setattr(mcp_server, "CLIENT", client)
    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
        "action": "reason", "problem": "7+12",
    }))
    assert result["success"] is True and result["text"] == "19"
    assert len(calls) == 4 and not claims

    # An explicit id requests durable replay and still needs the journal.
    result = client.request("/api/reason", {"problem": "7+12"}, request_id="explicit-1")
    assert result["status_code"] == 503
    assert len(calls) == 4 and claims == [True]


@pytest.mark.parametrize("flags", [{"complete": False}, {"incomplete": True}, {"operation_not_started": True}])
def test_mcp_reason_preserves_incomplete_backend_outcome(public_http_hub, monkeypatch, flags):
    url, app, root = public_http_hub
    monkeypatch.setattr(app.services, "reason", lambda payload, **kwargs: {
        "success": True, "text": "unfinished", **flags,
    })
    client = HubClient(config_path=str(root / "config.toml"), auto_start=False)
    client.base_url = url
    client._http_port = urlsplit(url).port
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
        "action": "reason", "problem": "synthetic",
    }))
    assert result["success"] is False
    assert result["incomplete"] is True
    assert result["error_code"] == "semantic_result_incomplete"


@pytest.mark.parametrize("extra", [
    {"conversation": True},
    {"delivery": "async"},
    {"profile": "saved"},
    {"operation": "other"},
    {"unknown_field": True},
])
def test_nonplain_reason_keeps_recovery_claim(public_http_hub, monkeypatch, extra):
    url, app, _ = public_http_hub

    def unavailable(*args, **kwargs):
        raise OSError("journal unavailable")

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    status, result = _post(url, "/api/reason", {"problem": "7+12", **extra})
    assert status == 503 and result["success"] is False


def test_plain_text_routes_do_not_require_a_journal(public_http_hub, monkeypatch, mcp_diagnostics_enabled):
    url, app, root = public_http_hub
    claims, calls = [], []

    def unavailable(*args, **kwargs):
        claims.append(True)
        raise OSError("journal unavailable")

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    for name in ("delegate", "review", "second_opinion"):
        def service(payload, *, cancel_event=None, _name=name):
            calls.append(_name)
            text = '{"verdict":"pass","findings":[]}' if _name == "review" else "completed"
            return {"success": True, "text": text}
        monkeypatch.setattr(app.services, name, service)
    client = HubClient(config_path=str(root / "config.toml"), auto_start=False)
    client.base_url = url
    client._http_port = urlsplit(url).port
    for path, payload, expected in (
        ("/api/delegate", {"task": "explain", "operation": "explore"}, "delegate"),
        ("/api/review", {"code": "x = 1", "instructions": "review", "delivery": "sync"}, "review"),
        ("/api/second-opinion", {"question": "is this right?", "candidate": "yes"}, "second_opinion"),
    ):
        result = client.request(path, payload)
        assert result.get("text") and calls[-1] == expected, (path, result, calls)
        result = client.request(path, payload, request_id="explicit-" + expected)
        assert result["status_code"] == 503
        status, _ = _post(url, path, {**payload, "profile": "stored"})
        assert status == 503
        status, _ = _post(url, path, {**payload, "delivery": "async"})
        assert status == 503
        status, _ = _post(url, path, {**payload, "operation": []})
        assert status == 503
    # Review defaults to auto delivery, which may create a durable job.
    status, _ = _post(url, "/api/review", {"code": "x = 1"})
    assert status == 503
    assert len(calls) == 3 and len(claims) == 13
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    for arguments, expected in (
        ({"action": "delegate", "task": "explain"}, "delegate"),
        ({"action": "review", "code": "x = 1"}, "review"),
        ({"action": "second_opinion", "question": "is this right?", "candidate": "yes"}, "second_opinion"),
    ):
        _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", arguments))
        assert result["success"] is True and result["text"] and calls[-1] == expected, (arguments, result)
    assert len(calls) == 6 and len(claims) == 13


def test_compression_and_completion_work_without_journal(public_http_hub, monkeypatch, mcp_diagnostics_enabled):
    url, app, root = public_http_hub
    claims, calls = [], []

    def unavailable(*args, **kwargs):
        claims.append(True)
        raise OSError("journal unavailable")

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    for name in ("compress", "complete_code", "route_context"):
        def service(payload, *, cancel_event=None, _name=name):
            calls.append(_name)
            return {"success": True, "text": "completed", "completion": "completed"}
        monkeypatch.setattr(app.services, name, service)
    client = HubClient(config_path=str(root / "config.toml"), auto_start=False)
    client.base_url = url
    client._http_port = urlsplit(url).port
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    for args, expected in (
        ({"action": "compress", "text": "some text"}, "compress"),
        ({"action": "complete_code", "prompt": "def f():", "candidate": ""}, "complete_code"),
        ({"action": "route", "task": "explain", "context": "some text"}, "route_context"),
    ):
        _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", args))
        assert result["success"] is True and calls[-1] == expected, (args, result)
    assert calls == ["compress", "complete_code", "route_context"] and not claims
    for path, payload in (
        ("/api/compress", {"text": "some text", "delivery": "async"}),
        ("/api/complete", {"prefix": "def f():", "extra": True}),
        ("/api/route", {"path": "a.py", "root": str(root), "query": "explain", "delivery": "async"}),
    ):
        status, _ = _post(url, path, payload)
        assert status == 503
    assert claims == [True, True, True]


def test_file_routing_uses_scoped_root_without_journal(public_http_hub, monkeypatch):
    url, app, root = public_http_hub
    calls, claims = [], []

    class Router:
        def route_file(self, repo, path, query):
            calls.append((repo, path, query))
            return {"success": True, "context": "selected source"}

    def unavailable(*args, **kwargs):
        claims.append(True)
        raise OSError("journal unavailable")

    monkeypatch.setattr(app.services, "token_router", Router())
    monkeypatch.setattr(app.recovery, "begin", unavailable)
    status, result = _post(url, "/api/route", {
        "root": str(root), "path": "a.py", "query": "explain",
    })
    assert status == 200 and result["context"] == "selected source"
    assert calls == [(str(root.resolve()), "a.py", "explain")] and not claims
    status, result = _post(url, "/api/route", {
        "root": str(root.parent), "path": "a.py", "query": "explain",
    })
    assert status == 403 and result["success"] is False
    assert len(calls) == 1 and not claims


def test_repository_delegate_reads_without_journal_but_publication_requires_it(public_http_hub, monkeypatch):
    url, app, root = public_http_hub
    claims, calls = [], []

    def unavailable(*args, **kwargs):
        claims.append(True)
        raise OSError("journal unavailable")

    def retrieve(repo, task, **kwargs):
        calls.append(("retrieve", repo, task))
        return {"success": True, "root": repo, "context": "source", "evidence": []}

    def generate(payload, **kwargs):
        calls.append(("generate", payload["task"]))
        return {"success": True, "text": "answer"}

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    monkeypatch.setattr(app.services, "_hybrid_context", retrieve)
    monkeypatch.setattr(app.services, "delegate", generate)
    client = HubClient(config_path=str(root / "config.toml"), auto_start=False)
    client.base_url = url
    client._http_port = urlsplit(url).port
    result = client.post("/api/delegate/repo", {"root": str(root), "task": "explain"})
    assert result["text"] == "answer"
    assert calls == [("retrieve", str(root.resolve()), "explain"), ("generate", "explain")]
    assert not claims
    for extra in ({"publish_task_products": True}, {"profile": "stored"}, {"task_id": "task-1"}):
        status, _ = _post(url, "/api/delegate/repo", {"root": str(root), "task": "explain", **extra})
        assert status == 503
    status, _ = _post(url, "/api/delegate/repo", {"root": str(root.parent), "task": "explain"})
    assert status == 403
    assert len(calls) == 2 and len(claims) == 3


def test_sync_diff_review_reads_without_journal(public_http_hub, monkeypatch):
    url, app, root = public_http_hub
    claims, calls = [], []

    def unavailable(*args, **kwargs):
        claims.append(True)
        raise OSError("journal unavailable")

    def review(payload, *, cancel_event=None):
        calls.append(payload)
        return {"success": True, "summary": "reviewed"}

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    monkeypatch.setattr(app.services, "review_diff", review)
    client = HubClient(config_path=str(root / "config.toml"), auto_start=False)
    client.base_url = url
    client._http_port = urlsplit(url).port
    # A supplied diff does not require a Git checkout.
    supplied = client.post("/api/review/diff", {"root": str(root), "diff": "+x = 1", "delivery": "sync"})
    assert supplied["summary"] == "reviewed" and calls[0]["root"] == str(root.resolve())
    (root / ".git").mkdir()
    result = client.post("/api/review/diff", {"root": str(root), "delivery": "sync"})
    assert result.get("summary") == "reviewed" and calls and calls[-1]["root"] == str(root.resolve()), (result, calls)
    status, result = _post(url, "/api/review/diff", {"diff": "+x = 1", "delivery": "sync"})
    assert status == 200 and result["summary"] == "reviewed"
    for ast_options in ({"mode": "ast"}, {"instructions": "AST"}):
        result = client.post("/api/review/diff", {"diff": "+x = 1", **ast_options})
        assert result["summary"] == "reviewed"
    status, result = _post(url, "/api/review/diff", {"diff": "+x = 1", "mode": "ast", "delivery": "auto"})
    assert status == 200 and result["summary"] == "reviewed"
    for payload in ({"diff": "+x = 1"},
                    {"diff": "+x = 1", "delivery": "async"},
                    {"diff": "+x = 1", "delivery": "sync", "task_id": "task-1"}):
        status, _ = _post(url, "/api/review/diff", payload)
        assert status == 503
    status, _ = _post(url, "/api/review/diff", {"root": str(root.parent), "delivery": "sync"})
    assert status == 403
    assert len(calls) == 6 and len(claims) == 3
