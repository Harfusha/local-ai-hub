from types import SimpleNamespace
import asyncio
from unittest.mock import patch

import pytest

from local_ai_hub.services import ServiceCoordinationMixin, ServiceRepositoryMixin


@pytest.mark.parametrize("mixin", [ServiceRepositoryMixin, ServiceCoordinationMixin])
def test_different_supplied_diffs_do_not_share_results(mixin):
    service = mixin.__new__(mixin)
    cache = {}
    service.deterministic = SimpleNamespace(generate_tests_for_diff=lambda _root, diff, path: {"analyzed_diff": diff})
    service.config = {}
    service._generate = lambda _model, prompt, *_args, **_kwargs: {
        "success": True, "text": "def test_first():\n    assert True" if "first" in prompt else "def test_second():\n    assert True",
    }

    def cached(operation, root, params, compute):
        key = (operation, root, params["diff"], params["path"])
        if key not in cache:
            cache[key] = compute()
        return cache[key]

    service.deterministic_operation = cached
    assert service.generate_tests_for_diff("root", "first")["analyzed_diff"] == "first"
    second = service.generate_tests_for_diff("root", "second")
    assert second["analyzed_diff"] == "second"
    assert second["test_skeleton"] == "def test_second():\n    assert True"
    assert "test_code" not in second
    assert service.generate_tests_for_diff("root", "first")["test_skeleton"] == "def test_first():\n    assert True"
    assert len(cache) == 2


def test_diff_generation_without_index_and_failed_model():
    service = ServiceRepositoryMixin.__new__(ServiceRepositoryMixin)
    service.deterministic = None
    service.config = {}
    service._generate = lambda *_args, **_kwargs: {"success": False, "error_code": "model_unavailable"}
    result = service.generate_tests_for_diff("root", "--- a/file.py\n+++ b/file.py\n")
    assert result["success"] is False
    assert result["error_code"] == "model_unavailable"
    assert result["complete"] is False


@pytest.mark.parametrize("path", ["/api/generate_tests", "/api/repo/generate_tests_for_diff", "/api/generate_tests_for_diff"])
def test_http_generation_respects_explicit_tasks_disable(path):
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.http_server import _http_hardware_capability_error
    from local_ai_hub.operation_contracts import operation_actions

    config = {"features": {"tasks": False}}
    assert _http_hardware_capability_error(path, {}, config)["status_code"] == 403
    assert _http_hardware_capability_error(path, {}, {}) is None
    assert "generate_tests_for_diff" not in operation_actions("local_ai_repo", FeatureSet(config))
    if path == "/api/generate_tests":
        assert _http_hardware_capability_error(path, {"template_only": True}, config) is None


def test_mcp_delivers_generated_diff_tests_once(tmp_path, monkeypatch, mcp_diagnostics_enabled):
    from local_ai_hub import mcp_server

    monkeypatch.setattr(mcp_server, "CFG", {**mcp_server.CFG, "server": {"state_dir": str(tmp_path)}})
    code = "def test_changed():\n    assert True\n"
    service = ServiceRepositoryMixin.__new__(ServiceRepositoryMixin)
    service.deterministic = None
    service.config = {}
    service._generate = lambda *_args, **_kwargs: {"success": True, "text": code}
    diff = "--- a/file.py\n+++ b/file.py\n@@ -1 +1 @@\n-old\n+new\n"

    def post(endpoint, payload, **_kwargs):
        if endpoint == "/api/repo/generate_tests_for_diff":
            return service.generate_tests_for_diff(payload["root"], diff=payload["diff"])
        return {"success": True}

    with patch.object(mcp_server.CLIENT, "post", side_effect=post):
        response = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "generate_tests_for_diff", "root": str(tmp_path), "diff": diff,
        }))
    assert response[1]["success"] is True
    assert response[1]["test_skeleton"] == code.strip()
    assert "test_code" not in response[1]
