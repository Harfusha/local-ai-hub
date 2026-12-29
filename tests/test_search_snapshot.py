from types import SimpleNamespace

import pytest

from local_ai_hub import http_server, mcp_server, service_repo_search
from local_ai_hub.services import LocalAIServices
from local_ai_hub.repo_tools import RepositoryTools


@pytest.fixture
def search_surfaces(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {"security": {"allowed_roots": [str(root)]}}
    calls = []

    def search(_service, root, query, **options):
        calls.append((root, query, options))
        return {"success": True, "results": [{"path": f"file{i}.py"} for i in range(5)],
                "has_more": False, "count_exact": True, "total_matches": 5}

    monkeypatch.setattr(service_repo_search, "repo_search", search)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config=service.config, recovery=None, services=service))

    def http(payload):
        handler = http_server.Handler.__new__(http_server.Handler)
        handler.path, handler.headers, handler._authorization_root = "/api/search", {}, str(root)
        handler._begin_trace = lambda _path: None
        handler._require_authorized = lambda: True
        handler._read_json = lambda: {"root": str(root), "query": "needle", "search_mode": "lexical", **payload}
        handler._validate_payload = lambda _path, _payload: None
        handler._bind_repository_root_payload = lambda _payload: True
        responses = []
        handler._send = lambda status, body: responses.append((status, body))
        handler.do_POST()
        return responses[0]

    def post(path, payload, **_kwargs):
        assert path == "/api/search"
        return service.repo_search(payload["root"], payload["query"],
            limit=payload.get("limit", 24), offset=payload.get("offset", 0),
            search_mode=payload.get("search_mode"), exact_count=payload.get("exact_count", False),
            search_snapshot=payload.get("search_snapshot", False), expected_revision=payload.get("expected_revision"),
            execution_budget=payload.get("execution_budget"),
            path_hints=payload.get("path_hints"))

    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(post=post))

    def mcp(**kwargs):
        return mcp_server.local_ai_repo(action="search", root=str(root), query="needle",
                                        search_mode="lexical", **kwargs)

    return root, calls, http, mcp, service


def test_snapshot_interleaves_http_and_mcp(search_surfaces):
    _root, calls, http, mcp, _service = search_surfaces
    status, first = http({"search_snapshot": True, "limit": 2})
    assert status == 200
    revision = first["search_revision"]
    second = mcp(expected_revision=revision, offset=2, limit=2, response_profile="minimal")
    status, last = http({"expected_revision": revision, "offset": 4, "limit": 2})
    assert status == 200
    assert [row["path"] for page in (first, second, last) for row in page["results"]] == [
        f"file{i}.py" for i in range(5)]
    assert second["search_revision"] == last["search_revision"] == revision
    assert last["has_more"] is False
    assert len(calls) == 1


def test_snapshot_starts_in_mcp_and_continues_over_http(search_surfaces):
    _root, calls, http, mcp, _service = search_surfaces
    first = mcp(search_snapshot=True, limit=2, response_profile="minimal")
    assert "search_revision" in first, repr(first)
    status, second = http({"expected_revision": first["search_revision"], "offset": 2, "limit": 2})
    assert status == 200 and second["search_revision"] == first["search_revision"]
    assert [row["path"] for row in second["results"]] == ["file2.py", "file3.py"]
    assert len(calls) == 1


def test_snapshot_binds_validated_execution_budget(search_surfaces):
    _root, calls, http, mcp, _service = search_surfaces
    budget = {"max_model_calls": 0}
    status, first = http({"search_snapshot": True, "limit": 1, "execution_budget": budget})
    assert status == 200 and first["execution_budget"]["limits"]["max_model_calls"] == 0
    second = mcp(expected_revision=first["search_revision"], offset=1, limit=1, execution_budget=budget)
    assert second["results"][0]["path"] == "file1.py"
    status, mismatch = http({"expected_revision": first["search_revision"], "offset": 1,
                             "execution_budget": {"max_model_calls": 1}})
    assert status == 409 and mismatch["error_code"] == "search_revision_mismatch"
    status, invalid = http({"search_snapshot": True, "execution_budget": {"max_model_calls": -1}})
    assert status == 400 and invalid["error_code"] == "invalid_execution_budget"
    assert len(calls) == 1


def test_snapshot_rejects_mismatch_expiry_and_revoked_root(search_surfaces):
    root, calls, http, _mcp, service = search_surfaces
    _, first = http({"search_snapshot": True, "limit": 1})
    revision = first["search_revision"]
    status, mismatch = http({"expected_revision": revision, "query": "different", "offset": 1})
    assert status == 409 and mismatch["error_code"] == "search_revision_mismatch"
    status, expired = http({"expected_revision": "0" * 64, "offset": 1})
    assert status == 409 and expired["error_code"] == "search_snapshot_expired"
    service.config["security"]["allowed_roots"] = []
    status, denied = http({"expected_revision": revision, "offset": 1})
    assert status == 403 and denied["results"] == []
    assert len(calls) == 1


def test_snapshot_reports_incomplete_source_coverage(tmp_path):
    from local_ai_hub.search_snapshot import snapshot_search

    def search(_root, _query, **_options):
        return {"success": True, "results": [{"path": "one.py"}], "has_more": False,
                "coverage_complete": False, "read_errors": 1, "rank_policy": "retrieval"}

    page = snapshot_search({}, search, root=str(tmp_path), query="needle", options={},
                           limit=1, offset=0, expected_revision=None, budget={})
    assert page["has_more"] is None and page["continuation_unavailable"] is True
    assert page["rank_policy"] == "retrieval" and page["next_offset"] is None


def test_real_lexical_snapshot_survives_source_changes(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    for name in ("alpha.py", "beta.py", "gamma.py"):
        (root / name).write_text("# needle\n", encoding="utf-8")
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {"server": {"state_dir": str(tmp_path / "state")}}
    service.repo_tools = RepositoryTools({"rag": {"extensions": [".py"]}})
    service.learner = service.deterministic = service.code_index = service.preprocessor = service.evidence_store = None
    service._repo_cache_state = lambda _root: {}
    service._repo_cached = lambda _name, _root, _params, compute, **_kwargs: compute()
    first = service.repo_search(str(root), "needle", search_mode="lexical", search_snapshot=True, limit=1)
    assert first["has_more"] is True
    (root / "beta.py").unlink()
    (root / "delta.py").write_text("# needle\n", encoding="utf-8")
    second = service.repo_search(str(root), "needle", search_mode="lexical",
                                 expected_revision=first["search_revision"], offset=1, limit=2)
    assert {row["path"] for row in first["results"] + second["results"]} == {"alpha.py", "beta.py", "gamma.py"}
    assert second["has_more"] is False
