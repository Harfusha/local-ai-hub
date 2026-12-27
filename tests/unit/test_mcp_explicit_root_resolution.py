"""Explicit bad roots cannot silently become the adapter workspace."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet


@pytest.fixture
def roots(tmp_path, monkeypatch):
    fallback = tmp_path / "fallback"; fallback.mkdir()
    allowed = tmp_path / "allowed"; allowed.mkdir()
    (fallback / "decoy.txt").write_text("FIXTURE_FALLBACK_ONLY", encoding="utf-8")
    (allowed / "decoy.txt").write_text("FIXTURE_ALLOWED_ONLY", encoding="utf-8")
    monkeypatch.setattr(mcp_server, "_workspace", str(fallback))
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"hardware":{"profile":"high"},
        "features":{"repo":True,"rag":True,"tasks":True,"work_orchestrator":True},
        "ollama":{"enabled":True},"models":{"fast_code":"fixture","general":"fixture"}}))
    return fallback, allowed


def test_omitted_relative_local_and_foreign_absolute_roots_keep_existing_meaning(roots):
    fallback, allowed=roots
    assert mcp_server._client_root("")==mcp_server._client_root(".")==str(fallback)
    assert mcp_server._client_root("child")==str(fallback/"child")
    assert mcp_server._client_root(str(allowed))==str(allowed)
    if os.name != "nt":
        assert mcp_server._client_root("D:\\repo\\src") == "D:/repo/src"
        assert mcp_server._client_root("\\\\server\\share\\repo") == "//server/share/repo"
        with pytest.raises(mcp_server.ClientRootResolutionError): mcp_server._client_root("D:relative")
        with pytest.raises(mcp_server.ClientRootResolutionError): mcp_server._client_root("\\relative_to_drive")


@pytest.mark.parametrize("bad", ["nul", "resolution_failure"])
@pytest.mark.parametrize("tool,action,params", [
    ("local_ai_repo","source",{"path":"decoy.txt","line_start":1,"line_end":1,"max_chars":512}),
    ("local_ai_artifact","source",{"path":"decoy.txt","line_start":1,"line_end":1,"max_chars":512}),
    ("local_ai_repo","search",{"query":"FIXTURE_FALLBACK_ONLY","search_mode":"lexical","limit":2}),
    ("local_ai_rag","search",{"query":"fixture"}),
    ("local_ai_work","submit",{"task":"fixture","mode":"bounded"}),
    ("local_ai_coord","claim",{"paths":["decoy.txt"],"owner":"fixture"}),
])
def test_explicit_malformed_root_never_reads_or_dispatches(roots, monkeypatch, bad, tool, action, params):
    fallback,allowed=roots;calls=[]
    def post(path,payload,**_kwargs):
        if path not in {"/api/telemetry/tool-accounting","/api/telemetry/adoption"}:
            calls.append(path)
        return {"success":True}
    monkeypatch.setattr(mcp_server.CLIENT,"post",post)
    root=str(allowed)
    if bad=="nul":root+="\x00"
    else:
        original=mcp_server.canonical_root
        def fail_only_requested(path):
            if str(path)==str(allowed):raise OSError("private exception must not escape")
            return original(path)
        monkeypatch.setattr(mcp_server,"canonical_root",fail_only_requested)
        if action == "source":
            # Direct source now uses the server's authorized root resolver,
            # not the generic adapter path resolver.
            from local_ai_hub import repository_scope
            original_authorized = repository_scope.canonical_repository_root
            def fail_authorized(path):
                if str(path)==str(allowed):
                    raise repository_scope.RepositoryScopeError("repository root cannot be resolved", "invalid_root")
                return original_authorized(path)
            monkeypatch.setattr(repository_scope,"canonical_repository_root",fail_authorized)
    _, page=asyncio.run(mcp_server.mcp.call_tool(tool,{"action":action,"root":root,**params}))
    assert page.get("success") is False and page.get("status_code")==400,page
    assert page.get("error_code")=="invalid_root" and page.get("retryable") is False
    assert "FIXTURE_FALLBACK_ONLY" not in str(page) and "private exception" not in str(page)
    assert calls==[]


def test_real_symlink_loop_never_uses_workspace(roots):
    fallback,allowed=roots;loop=allowed/"loop"
    try:loop.symlink_to(loop,target_is_directory=True)
    except OSError as exc:
        if os.name=="nt" and getattr(exc,"winerror",None)==1314:pytest.skip("Windows symlink fixture requires privilege")
        raise
    # Python 3.13 may leave an unresolved spelling instead of raising here;
    # either outcome must never become the unrelated workspace.
    try:assert mcp_server._client_root(str(loop))!=str(fallback)
    except mcp_server.ClientRootResolutionError:pass
