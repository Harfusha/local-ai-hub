"""Isolated HTTP/MCP behavior for indexed workspaces and knowledge metadata."""

import json
from urllib.parse import urlencode
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests.test_http_route_operation_acceptance import running_http_hub as _running_http_hub

running_http_hub = _running_http_hub


def _request(url, payload=None):
    request = Request(url, data=json.dumps(payload).encode() if payload is not None else None,
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=15) as response:
            return json.load(response)
    except HTTPError as exc:
        raise AssertionError((exc.code, exc.read().decode())) from exc


def test_http_index_and_workspace_listing(running_http_hub, tmp_path, monkeypatch):
    base, app = running_http_hub
    monkeypatch.setattr(app.rag.legacy_store, "_embedding_retrieval_route", lambda *_a, **_k: None)
    root = tmp_path / "source"
    root.mkdir()
    (root / "guide.py").write_text("def orchid_marker():\n    return 'violet'\n", encoding="utf-8")
    indexed = _request(base + "/api/rag/index", {"root": str(root), "delivery": "sync"})
    assert indexed["success"] and indexed["files"] == 1, indexed
    listing = _request(base + "/api/rag/workspaces" + "?" + urlencode({"limit": 10, "offset": 0}))
    assert listing["success"] and listing["workspaces"], listing
    assert any(row["workspace_id"] == indexed["workspace"] for row in listing["workspaces"]), listing


def test_http_knowledge_metadata_preview(running_http_hub, tmp_path):
    base, _ = running_http_hub
    result = _request(base + "/api/repo/knowledge/metadata-preview" + "?" + urlencode({"root": str(tmp_path.resolve())}))
    assert result["success"] and result["scope"] == "declared_knowledge_metadata", result
    assert result["root"] == str(tmp_path.resolve()) and isinstance(result["kinds"], list)
