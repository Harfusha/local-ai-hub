import http.client
import json
from pathlib import Path
from urllib.parse import urlsplit

from local_ai_hub.operational_mode import set_operational_mode
from tests.test_http_route_operation_acceptance import running_http_hub


def test_restricted_http_search_keeps_lexical_available(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    root = tmp_path / "source"
    root.mkdir()
    (root / "booking.py").write_text("def can_book_capacity(used, limit):\n    return used < limit\n", encoding="utf-8")
    state_dir = Path(app.async_jobs.path).parent
    monkeypatch.setattr(app.rag, "search", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("RAG dispatched")))
    address = urlsplit(base_url)

    def search(mode):
        connection = http.client.HTTPConnection(address.hostname, address.port, timeout=15)
        try:
            connection.request("POST", "/api/search", body=json.dumps({
                "root": str(root), "query": "can_book_capacity", "search_mode": mode, "limit": 5,
            }), headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, json.load(response)
        finally:
            connection.close()

    for mode in ("gaming", "preprocessing"):
        set_operational_mode(state_dir, mode)
        status, lexical = search("lexical")
        assert status == 200 and lexical["success"], lexical
        assert any(row["path"].endswith("booking.py") for row in lexical["results"]), lexical
        status, blocked = search("rag")
        assert blocked["error_code"] == "operational_mode_blocked", (status, blocked)
