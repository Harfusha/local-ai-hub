import ast
from types import SimpleNamespace

from local_ai_hub.service_code_assist import complete_code


def test_python_fim_completion_preserves_executable_body_without_claiming_validation():
    prefix = "def add_tax(amount: float, rate: float) -> float:\n"
    body = "    return amount * (1 + rate)\n"

    def generate(*args, **kwargs):
        return {"success": True, "text": body, "model": "qwen2.5-coder:3b"}

    services = SimpleNamespace(
        config={"models": {"fast_code": "qwen2.5-coder:3b"}},
        _generate=generate,
    )
    result = complete_code(services, {"prefix": prefix, "suffix": "", "max_tokens": 64})

    assert result["success"] is True
    assert result["validated"] is False
    assert result["validation"] == "not_run"
    assert result["completion"] == body

    namespace = {}
    exec(compile(ast.parse(prefix + result["completion"]), "<completion-test>", "exec"), namespace)
    assert namespace["add_tax"](200, 0.07) == 214.0


def test_python_fim_completion_rejects_invalid_syntax():
    prefix = "def add_tax(amount: float, rate: float) -> float:\n"
    invalid_body = "    return return amount * (1 + rate)\n\nif"

    def generate(*args, **kwargs):
        return {"success": True, "text": invalid_body, "model": "qwen2.5-coder:3b"}

    services = SimpleNamespace(
        config={"models": {"fast_code": "qwen2.5-coder:3b"}},
        _generate=generate,
    )
    result = complete_code(services, {
        "prefix": prefix, "suffix": "", "max_tokens": 64, "language": "python",
    })

    assert result["success"] is False
    assert result["validated"] is False
    assert result["error_code"] == "invalid_python_completion"
    assert result["validation"] == "python_syntax"
    assert "completion" not in result


def test_python_fim_completion_marks_syntax_checked_result_validated():
    prefix = "def add_tax(amount: float, rate: float) -> float:\n"
    body = "    return amount * (1 + rate)\n"

    def generate(*args, **kwargs):
        return {"success": True, "text": body, "model": "qwen2.5-coder:3b"}

    services = SimpleNamespace(
        config={"models": {"fast_code": "qwen2.5-coder:3b"}},
        _generate=generate,
    )
    result = complete_code(services, {
        "prefix": prefix, "suffix": "", "max_tokens": 64, "language": "python",
    })

    assert result["success"] is True
    assert result["validated"] is True
    assert result["validation"] == "python_syntax"


def test_mcp_code_completion_forwards_explicit_language(monkeypatch):
    import asyncio

    from local_ai_hub import mcp_server
    from local_ai_hub.features import FeatureSet

    class Client:
        payload = None

        def post(self, path, payload, **kwargs):
            assert path == "/api/complete"
            self.payload = payload
            return {"success": True}

    client = Client()
    monkeypatch.setattr(mcp_server, "CLIENT", client)

    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({
        "features": {"tasks": True}, "ollama": {"enabled": True}, "models": {"fast_code": "fixture-model"},
    }))
    response = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
        "action": "complete_code", "prompt": "x = ", "candidate": "", "language": "python", "max_tokens": 64,
    }))
    assert response[1]["success"], response[1].get("error", response[1])
    assert client.payload["language"] == "python"
