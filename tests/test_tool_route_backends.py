import pytest

from local_ai_hub.llama_cpp import LlamaCppRouter
from local_ai_hub.work_contracts import _configured_tool_exploration_route


@pytest.mark.parametrize("model", ["local-model", "served-alias"])
def test_enabled_tool_exploration_accepts_llama_cpp_route(model):
    config = {
        "work_orchestrator": {"tool_exploration": {"enabled": True, "model": model}},
        "llama_cpp": {"mode": "on", "models": {"local-model": {"served_model": "served-alias"}}},
    }
    assert _configured_tool_exploration_route(config) == {"available": True, "model": model}
    tools = [{"type": "function", "function": {"name": "repo_search", "parameters": {"type": "object"}}}]
    payload = LlamaCppRouter._openai_payload(
        "/api/chat", {"model": model, "messages": [], "tools": tools}, {"served_model": "served-alias"}
    )
    assert payload["model"] == "served-alias"
    assert payload["tools"] == tools
