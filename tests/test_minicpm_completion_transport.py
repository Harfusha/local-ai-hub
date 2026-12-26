from local_ai_hub.model_policy import ModelExecutionPolicy
from test_generation_execution_policy import _service


def test_completion_sends_thinking_disabled_to_backend(tmp_path):
    hub, runtime, _ = _service(tmp_path)
    model = "minicpm5:15b-a2.5b-q4-k-m"
    hub.config["models"]["fast_code"] = model
    hub.config["model_execution"]["fast"]["thinking"] = True
    hub.model_policy = ModelExecutionPolicy(hub.config)
    runtime.behavior = lambda **_: {
        "response": "a + b", "done": True, "done_reason": "stop",
        "prompt_eval_count": 12, "eval_count": 3, "_lah_provider": "ollama",
    }

    result = hub.complete_code({"prefix": "def add(a, b):\n    return ", "max_tokens": 64})
    assert result["success"] is True, result
    assert result["completion"] == "a + b"
    assert len(runtime.calls) == 1
    assert runtime.calls[0]["payload"]["model"] == model
    assert runtime.calls[0]["payload"]["think"] is False
