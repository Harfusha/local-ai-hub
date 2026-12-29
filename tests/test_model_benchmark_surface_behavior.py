"""Loopback HTTP model inventory checks with an in-memory provider."""

import http.client
import io
import json
from types import SimpleNamespace
from urllib.parse import urlsplit

from tests.test_http_route_operation_acceptance import running_http_hub


def _request(base_url, path, payload=None):
    endpoint = urlsplit(base_url)
    connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=10)
    try:
        body = json.dumps(payload) if payload is not None else None
        connection.request("POST" if body is not None else "GET", path, body=body,
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def test_http_models_lists_installed_identity_without_claiming_residency(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    runtime = SimpleNamespace(model_listing_details=lambda: [
        {"name": "fixture:1", "installed": True, "backend": "ollama", "size_bytes": 2048},
        {"name": "fixture:2", "installed": False},
    ])
    with monkeypatch.context() as patch:
        patch.setattr(app, "runtime", runtime)
        status, body = _request(base_url, "/api/models")
    assert status == 200 and body["object"] == "list"
    assert [(row["id"], row["installed"], row["loaded"]) for row in body["data"]] == [
        ("fixture:1", True, None), ("fixture:2", False, None),
    ]
    assert body["data"][0]["size_bytes"] == 2048
    assert body["data"][1]["size_bytes"] is None


def test_http_tags_and_ps_preserve_verified_inventory_and_placement(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    digest = "a" * 64
    listing = {"complete": True, "models": [
        {"name": "fixture:1", "digest": digest, "size_bytes": 2048, "context_length": 4096},
    ]}
    resident = {"complete": True, "models": [
        {"name": "fixture:1", "backend": "fixture", "digest": digest, "size_bytes": 2048,
         "vram_bytes": 1024, "cpu_bytes": 1024, "context_length": 4096,
         "placement_observed": True, "placement_source": "fixture"},
    ]}
    runtime = SimpleNamespace(model_listing_inventory=lambda: listing,
                              loaded_model_inventory=lambda **_: resident)
    with monkeypatch.context() as patch:
        patch.setattr(app, "runtime", runtime)
        tags_status, tags = _request(base_url, "/api/tags")
        ps_status, ps = _request(base_url, "/api/ps")
        resident["models"][0]["digest"] = "b" * 64
        stale_status, stale = _request(base_url, "/api/ps")
    assert tags_status == 200 and tags["identity_complete"] is True
    assert tags["models"][0]["digest"] == digest
    assert ps_status == 200 and ps["models"][0]["identity_state"] == "verified"
    assert ps["models"][0]["size_vram"] == 1024 and ps["models"][0]["placement_observed"] is True
    assert stale_status == 503 and stale["models"][0]["identity_state"] == "stale"
    assert stale["complete"] is False


def test_model_management_distinguishes_unknown_vram_and_partial_inventory(running_http_hub, monkeypatch):
    base_url, _app = running_http_hub
    tags = {"models": [{"name": "cold"}, {"name": "cpu"}, {"name": "missing"}, {"name": "invalid"}]}
    ps = {"models": [{"model": "cpu", "size_vram": 0}, {"model": "missing"},
                     {"model": "invalid", "size_vram": -1048576}]}

    def upstream(req, **_kwargs):
        path = urlsplit(req.full_url).path
        return io.BytesIO(json.dumps({"/api/tags": tags, "/api/ps": ps}[path]).encode())

    monkeypatch.setattr("urllib.request.urlopen", upstream)
    status, listing = _request(base_url, "/api/models/manage")
    assert status == 200 and listing["running_status_available"] is True
    assert {row["name"]: (row["running"], row["vram_mb"]) for row in listing["models"]} == {
        "cold": (False, 0), "cpu": (True, 0), "missing": (True, None), "invalid": (True, None),
    }

    ps.update(complete=False, models=[])
    status, listing = _request(base_url, "/api/models/manage")
    assert status == 200 and listing["success"] and listing["count"] == 4
    assert listing["running_status_available"] is False
    assert all(row["running"] is None and row["vram_mb"] is None for row in listing["models"])


def test_http_model_management_enriches_exact_tags_and_rejects_missing_name(running_http_hub, monkeypatch):
    base_url, _app = running_http_hub
    requests = []

    def upstream(req, **_kwargs):
        requests.append(req.full_url)
        if req.full_url.endswith("/api/tags"):
            result = {"models": [{"name": "fixture:1", "size": 2**30},
                                 {"name": "fixture:1-extra", "size": 2**30}]}
        elif req.full_url.endswith("/api/ps"):
            result = {"models": [{"model": "fixture:1", "size_vram": 2**20}]}
        else:
            raise AssertionError("unexpected upstream request")
        return io.BytesIO(json.dumps(result).encode())

    with monkeypatch.context() as patch:
        patch.setattr("urllib.request.urlopen", upstream)
        status, listing = _request(base_url, "/api/models/manage")
        post_status, rejected = _request(base_url, "/api/models/manage", {"action": "pull"})
    assert status == 200 and listing["success"] and listing["count"] == 2
    assert [(row["name"], row["running"], row["vram_mb"]) for row in listing["models"]] == [
        ("fixture:1", True, 1.0), ("fixture:1-extra", False, 0),
    ]
    assert post_status == 400
    assert rejected["success"] is False and rejected["error"] == "model parameter required"
    assert rejected["status_code"] == 400 and rejected["operation_not_started"] is True
    assert rejected["terminal"] is True and rejected["retryable"] is False
    assert [url.rsplit("/", 1)[-1] for url in requests] == ["tags", "ps"]
