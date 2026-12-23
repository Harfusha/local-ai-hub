import json
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from test_http_post_repository_analysis_baseline import _install_service_spies, _post, public_http_hub
from local_ai_hub import app_runtime
from local_ai_hub.resilience import RecoveryJournal


@pytest.fixture(autouse=True)
def disable_model_prewarm(monkeypatch):
    monkeypatch.setattr(app_runtime, "_wait_for_prewarm_backend", lambda *args: False)


def test_source_context_survives_optional_memory_revision_failure(public_http_hub, monkeypatch):
    base_url, app, root = public_http_hub

    def unavailable(*args, **kwargs):
        raise OSError("memory unavailable")

    monkeypatch.setattr(app.services, "_adaptive_memory_revision", unavailable)
    monkeypatch.setattr(app.services, "_hybrid_context", lambda *args, **kwargs: {
        "success": True, "context": "source evidence", "evidence": [],
    })
    payload = {"root": str(root), "query": "source", "mode": "adaptive", "path_hints": []}
    status, result = _post(base_url, "/api/context/pack", payload)
    assert status == 200 and result["context"] == "source evidence"
    assert result["memory_revision_unavailable"] is True
    status, result = _post(base_url, "/api/context/pack", {**payload, "guarded": True, "task_id": "task_fixture"})
    assert status == 500 and result["stop_code"] == "context_memory_revision_unavailable", (status, result)


def test_unavailable_recovery_journal_status_is_http_200_and_does_not_create_database(
    public_http_hub, monkeypatch,
):
    from local_ai_hub import http_server

    base_url, app, _root = public_http_hub
    unavailable_dir = app.recovery.path.parent / "unavailable-status-fixture"
    unavailable_dir.mkdir()
    (unavailable_dir / "recovery.unavailable").touch()
    app.recovery = RecoveryJournal(unavailable_dir)
    database = app.recovery.path
    assert database.exists() is False

    for diagnostics_enabled in (False, True):
        monkeypatch.setattr(
            http_server, "detailed_diagnostics_enabled",
            lambda *_args, _enabled=diagnostics_enabled, **_kwargs: _enabled,
        )
        with urlopen(f"{base_url}/api/status?scope=process", timeout=5) as response:
            assert response.status == 200
            payload = json.load(response)

        assert payload["success"] is False
        assert payload["degraded"] is True
        assert payload["dependency_status"]["recovery"]["degraded"] is True
        if diagnostics_enabled:
            recovery = payload["recovery"]
            assert recovery["status_available"] is False
            assert recovery["journal_available"] is False
            assert recovery["counts"] == {}
            assert recovery["recent"] == []
        else:
            assert "recovery" not in payload

        with urlopen(f"{base_url}/api/live/status?light=1", timeout=10) as response:
            assert response.status == 200
            live_payload = json.load(response)
        assert live_payload["dependency_status"]["recovery"]["degraded"] is True

        try:
            response = urlopen(f"{base_url}/ready", timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            assert response.status == 503
            readiness = json.load(response)
        assert readiness["ready"] is False
        assert readiness["reason"] == "recovery_journal_unavailable"
        assert readiness["retryable"] is False
        assert database.exists() is False


@pytest.mark.parametrize(("path", "fields", "route"), [
    ("/api/git/status", {}, "git_status"),
    ("/api/git/diff", {}, "git_diff"),
    ("/api/git/history_search", {"query": "needle"}, "git_history_search"),
    ("/api/repo/state", {}, "repo_state"),
    ("/api/repo/find_files", {"pattern": "*.py"}, "find_files"),
    ("/api/repo/file_info", {"path": "a.py"}, "file_info"),
])
def test_readonly_git_post_works_when_journal_unavailable(public_http_hub, monkeypatch, path, fields, route):
    base_url, app, root = public_http_hub
    calls = _install_service_spies(monkeypatch, app)
    for name in ("find_files", "file_info"):
        def read(*args, _name=name, **kwargs):
            calls.append((_name, args, kwargs))
            return {"success": True, "route": _name}
        monkeypatch.setattr(app.repo_tools, name, read)
    claims = []

    def unavailable(*args, **kwargs):
        claims.append(True)
        raise OSError("journal unavailable")

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    status, result = _post(base_url, path, {"root": str(root), **fields})
    assert status == 200
    assert result == {"success": True, "route": route}
    assert calls and not claims


def test_batch_edit_still_requires_journal(public_http_hub, monkeypatch):
    base_url, app, root = public_http_hub
    claims = []

    def unavailable(*args, **kwargs):
        claims.append(True)
        raise OSError("journal unavailable")

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    status, result = _post(base_url, "/api/code/batch_replace", {
        "root": str(root), "edits": [{"path": "a.py", "old": "old", "new": "new"}],
    })
    assert status == 503
    assert result["success"] is False
    assert claims == [True]


@pytest.mark.parametrize(("path", "action", "service"), [
    ("/api/work-orders", "status", "work"),
    ("/api/async-jobs", "status", "async"),
])
def test_job_status_does_not_claim_journal(public_http_hub, monkeypatch, path, action, service):
    base_url, app, _ = public_http_hub
    target = app.work_orchestrator if service == "work" else app.async_jobs
    if service == "work":
        monkeypatch.setattr(target, "enabled", True)
    monkeypatch.setattr(target, "status", lambda job_id: {"success": True, "id": job_id})
    claims = []

    def unavailable(*args, **kwargs):
        claims.append(True)
        raise OSError("journal unavailable")

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    status, result = _post(base_url, path, {"action": action, "work_id": "test-id", "job_id": "test-id"})
    assert status == 200 and result["id"] == "test-id"
    assert not claims


def test_memory_find_does_not_claim_journal(public_http_hub, monkeypatch):
    base_url, app, _ = public_http_hub
    monkeypatch.setattr(app.agent_memory, "find", lambda **kwargs: [])
    claims = []

    def unavailable(*args, **kwargs):
        claims.append(True)
        raise OSError("journal unavailable")

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    status, result = _post(base_url, "/api/agent-state/memory", {"action": "find", "scope": "global"})
    assert status == 200 and result["records"] == []
    assert not claims


def test_task_and_memory_mutations_keep_journal():
    from local_ai_hub.http_routes_post import _post_needs_recovery_claim

    for path, reads, writes in (
        ("/api/agent-state/tasks", ("get", "list"), ("create", "transition", "claim")),
        ("/api/agent-state/memory", ("get", "find", "relation_find"), ("record", "delete")),
    ):
        assert all(not _post_needs_recovery_claim(path, {"action": action}) for action in reads)
        assert all(_post_needs_recovery_claim(path, {"action": action}) for action in writes)


def test_readonly_analysis_and_db_query_work_without_journal(public_http_hub, monkeypatch):
    from local_ai_hub import http_server
    from local_ai_hub.http_server import Handler

    base_url, app, root = public_http_hub
    calls = []

    def unavailable(*args, **kwargs):
        calls.append(True)
        raise OSError("journal unavailable")

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    for name in ("repo_topology", "affected_tests", "test_matrix", "security_audit"):
        monkeypatch.setattr(app.services, name, lambda *args, _name=name, **kwargs: {"success": True, "route": _name})
    monkeypatch.setattr(Handler, "_handle_db_query", lambda self, db, query: {"success": True, "route": "db_query"})
    for path, expected in (
        ("/api/repo/topology", "repo_topology"), ("/api/repo/affected_tests", "affected_tests"),
        ("/api/test_matrix", "test_matrix"), ("/api/security_audit", "security_audit"),
        ("/api/db/query", "db_query"),
    ):
        if path == "/api/db/query":
            status, result = _post(base_url, path, {})
            assert status == 409 and result["error_code"] == "detailed_diagnostics_disabled"
            monkeypatch.setattr(http_server, "detailed_diagnostics_enabled", lambda *args, **kwargs: True)
        status, result = _post(base_url, path, {"root": str(root)})
        assert status == 200 and result["route"] == expected, (path, status, result)
    assert not calls


def test_repository_navigation_does_not_depend_on_journal(public_http_hub, monkeypatch):
    base_url, app, root = public_http_hub
    claims = []

    def unavailable(*args, **kwargs):
        claims.append(True)
        raise OSError("journal unavailable")

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    routes = (
        ("/api/repo/profile", "repo_profile"),
        ("/api/repo/map", "repo_map"),
        ("/api/repo/code-index", "code_query"),
        ("/api/repo/diagnose", "repo_diagnose"),
        ("/api/repo/briefing", "repo_briefing"),
        ("/api/repo/deterministic", "deterministic_query"),
        ("/api/repo/callers", "callers"),
        ("/api/code/callees", "callees"),
        ("/api/repo/call_graph", "call_graph"),
        ("/api/code/symbol", "code_inspect_symbol"),
        ("/api/code/find_symbol", "code_find_symbol"),
        ("/api/code/find_implementations", "code_find_implementations"),
        ("/api/code/implementations", "code_find_implementations"),
        ("/api/code/find_referencing_symbols", "code_find_referencing_symbols"),
        ("/api/code/symbols_overview", "code_symbols_overview"),
        ("/api/code/diagnostics", "code_diagnostics"),
        ("/api/code/ast_outline", "ast_outline"),
        ("/api/code/declaration", "code_find_declaration"),
        ("/api/repo/structural_search", "structural_search"),
        ("/api/repo/context_budget", "context_budget"),
        ("/api/repo/investigate", "repo_investigate"),
        ("/api/search", "repo_search"),
        ("/api/refactor_impact", "refactor_impact"),
        ("/api/resolve_imports", "resolve_imports"),
        ("/api/repo/impact", "repo_impact"),
    )
    for path, method in routes:
        monkeypatch.setattr(app.services, method, lambda *args, _method=method, **kwargs: {"success": True, "method": _method})
        payload = {"root": str(root), "symbol": "example", "pattern": "example", "path": "example.py"}
        if path == "/api/refactor_impact":
            payload["file"] = payload.pop("path")
        if path == "/api/resolve_imports":
            payload.pop("symbol")
            payload["symbols"] = ["example"]
        status, result = _post(base_url, path, payload)
        assert status == 200 and result["method"] == method, (path, status, result)
    monkeypatch.setattr(app.repo_tools, "git_status", lambda *args, **kwargs: {"success": True, "method": "git_status"})
    status, result = _post(base_url, "/api/repo/git_status", {"root": str(root)})
    assert status == 200 and result["method"] == "git_status"
    assert not claims


def test_incident_find_is_readonly_but_record_is_not():
    from local_ai_hub.http_routes_post import _post_needs_recovery_claim

    assert not _post_needs_recovery_claim("/api/agent-state/incidents", {"action": "find"})
    assert _post_needs_recovery_claim("/api/agent-state/incidents", {"action": "record"})
    assert _post_needs_recovery_claim("/api/repo/batch_edit", {})


def test_rag_and_knowledge_search_do_not_claim_journal(public_http_hub, monkeypatch):
    from local_ai_hub import http_routes_post, repo_knowledge

    base_url, app, root = public_http_hub
    claims = []

    def unavailable(*args, **kwargs):
        claims.append(True)
        raise OSError("journal unavailable")

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    monkeypatch.setattr(app.services, "_touch_project", lambda *args: None)
    monkeypatch.setattr(http_routes_post, "run_rag_search_with_fallback",
                        lambda *args, **kwargs: {"success": True, "route": "rag"})
    monkeypatch.setattr(repo_knowledge, "query_repository_knowledge",
                        lambda *args, **kwargs: {"success": True, "route": "knowledge"})
    workspace = app.rag.workspace_id(str(root))
    for path, route in (("/api/rag/search", "rag"), ("/api/repo/knowledge/query", "knowledge")):
        status, result = _post(base_url, path, {"root": str(root), "workspace": workspace, "query": "example"})
        assert status == 200 and result["route"] == route, (path, status, result)
    assert not claims


def test_artifact_and_evidence_reads_do_not_claim_journal(public_http_hub, monkeypatch):
    base_url, app, root = public_http_hub
    claims = []

    def unavailable(*args, **kwargs):
        claims.append(True)
        raise OSError("journal unavailable")

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    monkeypatch.setattr(app.artifacts, "get", lambda *args, **kwargs: {"success": True, "route": "artifact"})
    monkeypatch.setattr(app.artifacts, "list", lambda **kwargs: [])
    monkeypatch.setattr(app.evidence, "get", lambda *args, **kwargs: {"success": True, "route": "evidence"})
    monkeypatch.setattr(app.repo_tools, "verify_evidence", lambda *args, **kwargs: {"success": True, "route": "verify"})
    for path, payload, expected in (
        ("/api/artifact/get", {"artifact_id": "sample"}, "artifact"),
        ("/api/artifact/list", {}, None),
        ("/api/evidence/get", {"evidence_id": "sample"}, "evidence"),
        ("/api/evidence/verify", {"root": str(root), "evidence": []}, "verify"),
    ):
        status, result = _post(base_url, path, payload)
        assert status == 200 and result["success"] is True, (path, status, result)
        if expected is not None:
            assert result["route"] == expected
    assert not claims
