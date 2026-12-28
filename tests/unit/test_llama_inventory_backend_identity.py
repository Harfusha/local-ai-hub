from local_ai_hub.ollama_models import OllamaModelsMixin


def test_llama_inventory_is_independent_of_ollama_endpoint_state():
    runtime = object.__new__(OllamaModelsMixin)
    runtime.config = {"ollama": {"enabled": False}, "llama_cpp": {"mode": "on", "models": {"served": {}}}}

    class Llama:
        def loaded_model_inventory(self, **kwargs):
            return {"complete": True, "endpoints": {"http://llama": "complete"},
                    "models": [{"name": "served", "endpoint_url": "http://llama", "backend": "llama.cpp-sycl"}]}

    runtime.llama_cpp = Llama()
    result = runtime.loaded_model_inventory(include_basalt=False)
    assert result["complete"] is True
    assert result["backends"]["llama_cpp"]["endpoints"] == {"http://llama": "complete"}
    assert result["backends"]["llama_cpp"]["models"][0]["name"] == "served"


def test_llama_inventory_failure_does_not_inherit_ollama_success():
    runtime = object.__new__(OllamaModelsMixin)
    runtime.config = {"ollama": {"enabled": True}, "llama_cpp": {"mode": "on", "models": {"served": {}}}}
    runtime.base_url = "http://ollama"
    runtime.request = lambda *args, **kwargs: {"models": [{"name": "ollama-model"}]}

    class Llama:
        def loaded_model_inventory(self, **kwargs):
            return {"complete": False, "models": []}

    runtime.llama_cpp = Llama()
    result = runtime.loaded_model_inventory(include_basalt=False)
    assert result["complete"] is False
    assert result["backends"]["ollama"]["complete"] is True
    assert result["backends"]["llama_cpp"]["complete"] is False
    assert result["backends"]["llama_cpp"]["models"] == []
    assert all(value == "unknown" for value in result["backends"]["llama_cpp"]["endpoints"].values())
