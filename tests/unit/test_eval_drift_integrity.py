import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub.services import LocalAIServices


@pytest.mark.parametrize("evaluation", [
    {"success": False, "error_code": "invalid_eval_suite_cases"},
    {"success": True, "summary": {"pass_rate": 0.0, "benchmark_valid": False, "role_mismatch": True}},
    {"success": True, "summary": {"pass_rate": 0.0, "benchmark_valid": True, "execution_failures": 1}},
    {"success": True, "summary": {}},
    {"success": True, "summary": {"pass_rate": float("nan")}},
    {"success": True, "summary": {"pass_rate": 0.5}, "cases": [{"status": "error"}]},
    {"success": True, "summary": {"pass_rate": 0.5}, "cases": [{"outcome_unknown": True}]},
])
def test_invalid_evaluation_does_not_replace_history(tmp_path, evaluation):
    history = tmp_path / "eval_history.json"
    original = b'{"demo":{"summary":{"pass_rate":0.75},"cases":[]}}'
    history.write_bytes(original)
    service = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}}, eval_suite=Mock(return_value=evaluation))
    result = LocalAIServices.eval_drift(service, {"suite_name": "demo"})
    assert result["success"] is False
    assert history.read_bytes() == original


def test_corrupt_history_is_not_overwritten(tmp_path):
    history = tmp_path / "eval_history.json"
    history.write_bytes(b"{broken")
    service = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}})
    result = LocalAIServices.eval_drift(service, {"suite_name": "demo", "current": {"summary": {"pass_rate": 0.5}}})
    assert result["success"] is False
    assert history.read_bytes() == b"{broken"


def test_history_write_failure_is_not_reported_as_success(tmp_path, monkeypatch):
    from local_ai_hub import process_utils

    def fail(*args, **kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr(process_utils, "atomic_write_file", fail)
    service = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}})
    result = LocalAIServices.eval_drift(service, {"suite_name": "demo", "current": {"summary": {"pass_rate": 0.5}}})
    assert result["success"] is False
    assert not (tmp_path / "eval_history.json").exists()


def test_actual_invalid_suite_propagates_without_writing_history(tmp_path):
    service = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}})
    service.eval_suite = lambda payload: LocalAIServices.eval_suite(service, payload)
    result = LocalAIServices.eval_drift(service, {"suite_name": "demo", "cases": []})
    assert result["success"] is False
    assert result["error_code"] == "invalid_eval_suite_cases"
    assert not (tmp_path / "eval_history.json").exists()


def test_initialized_service_uses_configured_state_directory(tmp_path):
    service = LocalAIServices(
        config={"server": {"state_dir": str(tmp_path)}},
        runtime=Mock(), scheduler=Mock(), embeddings=Mock(), artifacts=Mock(),
        telemetry=Mock(), repo_tools=Mock(), repo_state=Mock(),
    )
    invalid = service.eval_drift({"current": {"summary": {"pass_rate": -1}}})
    assert invalid["error_code"] == "invalid_eval_result"
    assert not (tmp_path / "eval_history.json").exists()
    valid = service.eval_drift({"suite_name": "test", "current": {"summary": {"pass_rate": 0.5}}})
    assert valid["success"] is True
    assert json.loads((tmp_path / "eval_history.json").read_text(encoding="utf-8"))["test"]["summary"]["pass_rate"] == 0.5


def test_model_change_starts_new_drift_baseline(tmp_path):
    service = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}})
    def run(model, rate):
        return LocalAIServices.eval_drift(service, {
            "suite_name": "demo", "current": {"model": model, "summary": {"pass_rate": rate}},
        })
    assert run("a", 0.8)["status"] == "baseline"
    changed = run("b", 0.2)
    assert changed["status"] == "baseline"
    assert changed["comparison_reason"] == "model_identity_changed"
    assert run("b", 0.5)["status"] == "improved"


def test_mcp_eval_drift_forwards_model(mcp_diagnostics_enabled, configured_mcp_text_route):
    import asyncio
    from local_ai_hub import mcp_server
    from unittest.mock import patch

    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True}) as post:
        response = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "eval_drift", "task": "demo", "model": "chosen-model",
        }))
    assert any(call.args[0] == "/api/task/eval_drift" for call in post.call_args_list), response[1].get("error")
    payload = next(call.args[1] for call in post.call_args_list if call.args[0] == "/api/task/eval_drift")
    assert payload["model"] == "chosen-model"


def test_observed_model_revision_change_starts_new_baseline(tmp_path):
    service = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}})
    def run(digest, rate):
        return LocalAIServices.eval_drift(service, {
            "suite_name": "demo", "current": {
                "model": "same", "model_digest": digest * 64, "summary": {"pass_rate": rate},
            },
        })
    assert run("a", 0.8)["status"] == "baseline"
    result = run("b", 0.1)
    assert result["status"] == "baseline"
    assert result["comparison_reason"] == "model_revision_changed"
