from types import SimpleNamespace

from local_ai_hub.services import LocalAIServices
from local_ai_hub.ollama_subagents import OllamaSubagentCatalog


def test_repository_profile_defers_availability_to_tool_agent():
    services = object.__new__(LocalAIServices)
    services.profile_catalog = OllamaSubagentCatalog({})

    lookups = []

    def unexpected_lookup():
        lookups.append(True)
        return []

    services.runtime = SimpleNamespace(installed_models=unexpected_lookup)
    calls = []

    def run_profile(*args, **kwargs):
        calls.append((args, kwargs))
        return {"success": True}

    services.tool_agent = SimpleNamespace(run_profile=run_profile)
    result = services.delegate_profile({"profile": "qwen-explorer", "root": "C:/repo", "task": "inspect"})
    assert lookups == []
    assert result["success"] is True
    assert calls[0][0][:3] == ("qwen-explorer", "inspect", "C:/repo")
