import asyncio

from local_ai_hub import mcp_server
from local_ai_hub.client import HubClient
from local_ai_hub.features import FeatureSet
from tests.test_http_route_operation_acceptance import running_http_hub


def test_evaluation_and_draft_through_mcp_http(running_http_hub, monkeypatch, mcp_diagnostics_enabled, tmp_path):
    base_url, app = running_http_hub
    app.config["models"] = {"fast_code": "fixture-model"}
    app.config["ollama"] = {"enabled": True}
    app.config.setdefault("features", {}).update({"tasks": True, "local_models": True})
    client = HubClient(auto_start=False)
    client.base_url = base_url
    client._http_port = int(base_url.rsplit(":", 1)[1])
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(app.debug_traces, "enabled", True)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(app.config))
    monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", None)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *a, **k: None)
    rate = [1.0]
    monkeypatch.setattr(app.services, "eval_suite", lambda payload: {
        "success": True, "model": "fixture-model", "summary": {"pass_rate": rate[0]}, "cases": [],
    })

    def evaluate():
        _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "eval_drift", "task": "fixture-suite",
        }))
        return result

    baseline = evaluate()
    assert baseline["success"] and baseline["status"] == "baseline", baseline
    rate[0] = 0.5
    regression = evaluate()
    assert regression["success"] and regression["status"] == "regressed", regression
    assert regression["drift_delta"] == -0.5
    rate[0] = 0.5
    stable = evaluate()
    assert stable["success"] and stable["status"] == "stable", stable

    generated = [{"success": True, "text": "def answer():\n    return 42"}]
    monkeypatch.setattr(app.services, "_generate", lambda *args, **kwargs: generated[0])

    def draft():
        _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "speculative_draft", "task": "Return 42", "candidate": "answer.py",
            "root": app.config["server"]["state_dir"], "model": "fixture-model",
        }))
        return result

    valid = draft()
    assert valid["success"] and valid["verification"]["syntax_valid"] is True, valid
    generated[0] = {"success": True, "text": "def broken(:"}
    invalid = draft()
    assert not invalid["success"] and invalid["error_code"] == "invalid_draft_syntax", invalid

    root = tmp_path / "source-project"
    root.mkdir()
    (root / "calculator.py").write_text("def calculate():\n    return 42\n", encoding="utf-8")
    captured = []

    def delegate(payload, **kwargs):
        captured.append(payload)
        return {"success": True, "text": "Fixture advice"}

    monkeypatch.setattr(app.services, "delegate", delegate)
    _, advice = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
        "action": "delegate", "root": str(root), "task": "Explain calculate in calculator.py",
        "max_tokens": 512,
    }))
    assert advice["success"] and advice["text"] == "Fixture advice", advice
    assert captured and "calculate" in captured[0]["context"], captured

    generated[0] = {"success": True, "text": "def test_calculate():\n    assert calculate() == 42"}
    patch = "--- a/calculator.py\n+++ b/calculator.py\n@@ -1,2 +1,2 @@ def calculate():\n def calculate():\n-    return 41\n+    return 42\n"
    _, tests = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
        "action": "generate_tests_for_diff", "root": str(root), "diff": patch,
    }))
    assert tests["success"] and "test_calculate" in tests["test_skeleton"], tests
    assert tests["validated"] is False and tests["requires_review"] is True, tests
