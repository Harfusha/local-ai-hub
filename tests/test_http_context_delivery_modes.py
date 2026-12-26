import http.client
import json
from urllib.parse import urlsplit

from tests.test_http_route_operation_acceptance import running_http_hub


def test_context_delivery_modes_use_real_source_without_model(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    root = tmp_path / "source"
    root.mkdir()
    (root / "booking.py").write_text("def can_book_capacity(used, limit):\n    return used < limit\n", encoding="utf-8")
    assert app.services.deterministic.update_file(str(root), "booking.py")["success"]
    app.services.config.setdefault("features", {})["rag"] = False
    app.services.config.setdefault("workflow", {})["context_model_relevance"] = False
    monkeypatch.setattr(app.services, "external_tools", None)
    monkeypatch.setattr(app.services, "preprocessor", None)
    monkeypatch.setattr(app.services, "_generate", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("model called")))
    address = urlsplit(base_url)

    def post(mode):
        payload = {"root": str(root), "query": "booking.py can_book_capacity", "max_tokens": 1024}
        if mode is not None:
            payload["mode"] = mode
        connection = http.client.HTTPConnection(address.hostname, address.port, timeout=20)
        try:
            connection.request("POST", "/api/context/pack", body=json.dumps(payload),
                               headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, json.load(response)
        finally:
            connection.close()

    for mode in (None, "adaptive", "fast"):
        status, result = post(mode)
        assert status == 200 and result["success"], (mode, result)
        assert result["delivery_mode"] == (mode or "adaptive")
        if mode == "fast":
            assert result["context_source"] == "deterministic-fast"
            assert result["degraded"] and result["continuation"]["mode"] == "adaptive"
        else:
            assert "return used < limit" in result["context"], (mode, result)
            assert any(item.get("path", "").endswith("booking.py") for item in result["evidence"])
    status, rejected = post("full")
    assert status == 400 and rejected["terminal"] and not rejected["retryable"], rejected
