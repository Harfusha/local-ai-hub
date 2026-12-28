"""Repository search provenance survives ordinary agent-facing projection."""

import json
from urllib.request import Request, urlopen

from local_ai_hub.agent_diagnostics import project_agent_response
from tests.test_http_route_operation_acceptance import running_http_hub


def test_http_search_preserves_source_and_count_certainty(running_http_hub, monkeypatch, tmp_path):
    base, app = running_http_hub
    result = {
        "success": True, "search_mode": "hybrid", "result_source": "lexical_fallback",
        "total_matches": None, "count_exact": False, "has_more": None,
        "results": [{"path": "orders.py", "text": "def settle_order(): pass",
                     "result_source": "lexical_fallback", "sources": ["lexical"]}],
    }
    monkeypatch.setattr(app.services, "repo_search", lambda *args, **kwargs: result)
    request = Request(base + "/api/search", data=json.dumps({
        "root": str(tmp_path), "query": "settle_order", "search_mode": "hybrid",
    }).encode(), headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=10) as response:
        wire = json.load(response)
    assert wire["search_mode"] == "hybrid"
    assert wire["result_source"] == "lexical_fallback"
    assert wire["total_matches"] is None and wire["count_exact"] is False
    assert wire["results"][0]["result_source"] == "lexical_fallback"
    assert wire["results"][0]["sources"] == ["lexical"]


def test_zero_count_and_untrusted_provenance_are_handled_on_reprojection():
    value = {"success": True, "search_mode": "lexical", "result_source": "lexical",
             "total_matches": 0, "count_exact": True, "results": []}
    projected = project_agent_response(value, enabled=False)
    assert project_agent_response(projected, enabled=False) == projected
    assert projected["total_matches"] == 0 and projected["count_exact"] is True
    value["result_source"] = "private arbitrary content"
    assert "result_source" not in project_agent_response(value, enabled=False)
