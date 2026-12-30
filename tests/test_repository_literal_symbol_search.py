"""A code identifier must not match unrelated words after token splitting."""
from local_ai_hub.repo_tools import RepositoryTools


def test_camelcase_symbol_search_keeps_the_literal_anchor(tmp_path):
    (tmp_path / "README.md").write_text("Model verification configuration\n", encoding="utf-8")
    (tmp_path / "identity.py").write_text(
        "class ProcessModelVerificationCache:\n    pass\n", encoding="utf-8"
    )
    tools = RepositoryTools({})
    result = tools.search(str(tmp_path), "ProcessModelVerificationCache", limit=3)
    assert result["success"] is True
    assert [row["path"] for row in result["results"]] == ["identity.py"]
    assert "ProcessModelVerificationCache" in result["results"][0]["text"]

    ordinary = tools.search(str(tmp_path), "model verification", limit=3)
    assert "README.md" in [row["path"] for row in ordinary["results"]]


def test_symbol_search_through_mcp_and_real_service(tmp_path, monkeypatch):
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_tools_repo import local_ai_repo
    from local_ai_hub.services import LocalAIServices

    (tmp_path / "README.md").write_text("Model verification configuration\n", encoding="utf-8")
    (tmp_path / "identity.py").write_text(
        "class ProcessModelVerificationCache:\n    pass\n", encoding="utf-8"
    )
    service = object.__new__(LocalAIServices)
    service.config = {"server": {"state_dir": str(tmp_path / "state")}}
    service.repo_tools = RepositoryTools(service.config)
    service.preprocessor = service.learner = service.evidence_store = service.deterministic = None

    def post(endpoint, payload, **options):
        assert endpoint == "/api/search"
        return service.repo_search(**payload, path_hints=options.get("path_hints"))

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = local_ai_repo(action="search", root=str(tmp_path),
                           query="ProcessModelVerificationCache", search_mode="lexical")
    assert result["success"] is True, result
    assert [row["path"] for row in result["results"]] == ["identity.py"], result


def test_source_literals_default_to_exact_current_source_without_rag(tmp_path, monkeypatch):
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_tools_repo import local_ai_repo
    from local_ai_hub.repo_tools import RepositoryTools
    from local_ai_hub.search_modes import default_search_mode
    from local_ai_hub.services import LocalAIServices

    (tmp_path / "source.py").write_text(
        'query = "SELECT * FROM projects"\nstatus="complete"\n', encoding="utf-8"
    )
    (tmp_path / "noise.py").write_text(
        'SELECT other FROM elsewhere\nstatus="incomplete"\n', encoding="utf-8"
    )
    service = object.__new__(LocalAIServices)
    service.config = {"server": {"state_dir": str(tmp_path / "state")}}
    service.repo_tools = RepositoryTools(service.config)
    service.preprocessor = service.learner = service.evidence_store = service.deterministic = None
    modes = []

    def post(endpoint, payload, **options):
        assert endpoint == "/api/search"
        modes.append(payload["search_mode"])
        return service.repo_search(**payload, path_hints=options.get("path_hints"))

    def unexpected_rag(*args, **kwargs):
        raise AssertionError("source literal must not dispatch RAG by default")

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    monkeypatch.setattr(service, "_repo_rag_search", unexpected_rag)
    for query in ('SELECT * FROM projects', 'status="complete"'):
        result = local_ai_repo(action="search", root=str(tmp_path), query=query, limit=8)
        assert result["success"] is True, result
        assert {row["path"] for row in result["results"]} == {"source.py"}
    assert modes == ["lexical", "lexical"]
    assert default_search_mode("How do I select projects from the database?") == "hybrid"
    assert default_search_mode("select projects from database") == "hybrid"
    assert default_search_mode("select * from projects") == "lexical"
    assert default_search_mode('Why is status="complete" returned?') == "hybrid"


def test_explicit_hybrid_source_literal_still_dispatches_rag(tmp_path, monkeypatch):
    from local_ai_hub.services import LocalAIServices

    service = object.__new__(LocalAIServices)
    service.config = {}
    calls = []

    def rag(*args):
        calls.append(args)
        return [], {"success": False, "terminal": True, "retryable": False}

    monkeypatch.setattr(service, "_repo_rag_search", rag)
    result = service.repo_search(str(tmp_path), 'status="complete"', search_mode="hybrid")
    assert len(calls) == 1
    assert result["success"] is False
