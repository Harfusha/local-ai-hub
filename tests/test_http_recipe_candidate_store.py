from __future__ import annotations

from types import SimpleNamespace

import local_ai_hub.http_api_get as http_api_get
from local_ai_hub.http_route_registry import select_get_handler


class _Handler:
    def __init__(self) -> None:
        self.sent: tuple[int, dict] | None = None

    def _send(self, status: int, payload: dict) -> None:
        self.sent = status, payload


def test_recipe_candidate_get_route_is_registered_and_lists_empty_store(monkeypatch, tmp_path):
    assert select_get_handler("/api/recipe-candidates") == "_handle_get_recipe_candidates"
    app = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}})
    monkeypatch.setattr(http_api_get.services_module, "APP", app)
    monkeypatch.setattr(
        http_api_get.RecipeCandidateStore,
        "list_versions",
        lambda self: [],
    )

    handler = _Handler()
    http_api_get.HttpGetMixin._handle_get_recipe_candidates(handler, {})

    assert handler.sent == (
        200,
        {
            "success": True,
            "candidate_versions": [],
            "execution": {"performed": False, "activation_performed": False},
        },
    )


def test_recipe_candidate_get_route_returns_persisted_versions_without_execution(monkeypatch, tmp_path):
    versions = [{"candidate_id": "portable-qwen", "version": "a" * 64}]
    app = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}})
    monkeypatch.setattr(http_api_get.services_module, "APP", app)
    monkeypatch.setattr(
        http_api_get.RecipeCandidateStore,
        "list_versions",
        lambda self: versions,
    )

    handler = _Handler()
    http_api_get.HttpGetMixin._handle_get_recipe_candidates(handler, {})

    assert handler.sent is not None
    assert handler.sent[0] == 200
    assert handler.sent[1]["candidate_versions"] == versions
    assert handler.sent[1]["execution"] == {
        "performed": False,
        "activation_performed": False,
    }


def test_recipe_candidate_get_route_rejects_query_overrides(monkeypatch):
    handler = _Handler()
    http_api_get.HttpGetMixin._handle_get_recipe_candidates(handler, {"state_dir": ["outside"]})

    assert handler.sent is not None
    assert handler.sent[0] == 400
    assert handler.sent[1]["error_code"] == "invalid_recipe_candidate_query"
