import json

from local_ai_hub.model_policy import ModelExecutionPolicy
from test_generation_execution_policy import _service


def test_short_classification_sends_no_thinking_to_backend(tmp_path):
    hub, runtime, _ = _service(tmp_path)
    model = "minicpm5:15b-a2.5b-q4-k-m"
    hub.config["models"]["fast_code"] = model
    hub.config["model_execution"]["fast"]["thinking"] = True
    hub.model_policy = ModelExecutionPolicy(hub.config)
    runtime.behavior = lambda **_: {
        "response": json.dumps({"label": "error", "spans": ["ERROR"]}),
        "done": True, "done_reason": "stop", "prompt_eval_count": 30,
        "eval_count": 12, "_lah_provider": "ollama",
    }

    result = hub.assist({
        "task_kind": "classify", "purpose": "log_level",
        "text": "ERROR: disk full; write failed.",
        "labels": ["info", "warning", "error"], "max_tokens": 64,
    })
    assert result["success"] is True, result
    assert result["result"]["label"] == "error"
    assert len(runtime.calls) == 1
    assert runtime.calls[0]["payload"]["model"] == model
    assert runtime.calls[0]["payload"]["think"] is False
