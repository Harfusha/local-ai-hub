import json
from urllib.request import Request, urlopen

from local_ai_hub.mcp_server import local_ai_repo
from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_preprocess_behavioral_bindings import indexed_project


def test_project_registration_update_search_and_unregister(indexed_project, monkeypatch):
    root, base, pre, _index = indexed_project
    # Drive only deterministic local phases, without background admission or models.
    monkeypatch.setattr(pre, "_yield", lambda: False)
    initial = local_ai_repo(action="preprocess", root=str(root))
    assert initial["success"] is True
    assert pre._project_row(str(root)) is not None

    def run_lexical_phases():
        assert pre._step_inventory(dict(pre._project_row(str(root)))) is True
        assert pre._step_hash(dict(pre._project_row(str(root)))) is True
        assert pre._step_lexical({"root": str(root)}) is True

    run_lexical_phases()
    assert pre.candidate_paths_lexical(str(root), "settle_order") == ["orders.py"]
    (root / "orders.py").write_text("def reconcile_ledger_unique():\n    return True\n", encoding="utf-8")
    refreshed = local_ai_repo(action="preprocess_refresh", root=str(root))
    assert refreshed["success"] is True
    run_lexical_phases()
    assert pre.candidate_paths_lexical(str(root), "reconcile_ledger_unique") == ["orders.py"]
    assert pre.candidate_paths_lexical(str(root), "settle_order") == []

    request = Request(
        base + "/api/search",
        data=json.dumps({"root": str(root), "query": "reconcile_ledger_unique", "search_mode": "lexical"}).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urlopen(request, timeout=15) as response:
        http_result = json.load(response)
    assert http_result["success"] is True
    assert any(hit["path"] == "orders.py" and "reconcile_ledger_unique" in hit["text"]
               for hit in http_result["results"])
    mcp_result = local_ai_repo(action="search", root=str(root), query="reconcile_ledger_unique", search_mode="lexical")
    assert mcp_result["success"] is True
    assert any(hit["path"] == "orders.py" for hit in mcp_result["results"])

    removed = local_ai_repo(action="preprocess_unregister", root=str(root))
    assert removed["success"] is True
    assert pre._project_row(str(root)) is None
