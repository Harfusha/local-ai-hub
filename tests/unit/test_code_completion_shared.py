import threading
from types import SimpleNamespace

import pytest

from local_ai_hub.service_code_assist import complete_code


@pytest.mark.parametrize("installed", [False, True])
@pytest.mark.parametrize("model,contract,raw", [
    ("fixture", "code-insertion-v1", False),
    ("qwen2.5-coder:3b", "qwen-fim-v1", True),
])
def test_completion_uses_shared_generation_for_both_configurations(installed, model, contract, raw):
    calls = []

    def generate(*args, **kwargs):
        calls.append((args, kwargs))
        return {"success": True, "text": "return x", "model": "fixture"}

    config = {"models": {"fast_code": model}}
    if installed:
        config["_execution_manifest"] = {}
    services = SimpleNamespace(config=config, _generate=generate)
    result = complete_code(services, {"prefix": "def f(x):", "suffix": ""})
    assert result["success"] and result["completion"] == "return x"
    assert len(calls) == 1
    assert calls[0][1].get("raw", False) is raw
    assert calls[0][1]["route"]["prompt_contract"] == contract
    assert calls[0][1]["allow_model_fallback"] is False


def test_completion_keeps_unknown_physical_outcome_on_cancel():
    cancel = threading.Event()

    def generate(*args, **kwargs):
        cancel.set()
        return {"success": False, "outcome_unknown": True, "retryable": False}

    services = SimpleNamespace(config={"models": {"fast_code": "fixture"}}, _generate=generate)
    result = complete_code(services, {"prefix": "x"}, cancel_event=cancel)
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False


@pytest.mark.parametrize("flag", ["outcome_unknown", "cleanup_unconfirmed", "in_progress"])
def test_completion_never_marks_unsettled_repetition_terminal(flag):
    def generate(*args, **kwargs):
        return {"success": False, "_lah_repetition_loop_detected": True,
                flag: True, "terminal": True, "retryable": True}

    services = SimpleNamespace(config={"models": {"fast_code": "fixture"}}, _generate=generate)
    result = complete_code(services, {"prefix": "x"})
    assert result[flag] is True
    assert result["terminal"] is False
    assert result["retryable"] is False


@pytest.mark.parametrize("prefix,suffix,inline", [
    ("def square(value):\n    return ", "", True),
    ("def square(value):", "", False),
    ("def square(value):\n    ", "", False),
    ("def square(value):\n    return ", "\nprint(square(2))", False),
])
def test_qwen_inline_completion_stops_at_line_boundary(prefix, suffix, inline):
    calls = []

    def generate(*args, **kwargs):
        calls.append(kwargs)
        return {"success": True, "text": "value * value"}

    services = SimpleNamespace(config={"models": {"fast_code": "qwen2.5-coder:3b"}}, _generate=generate)
    result = complete_code(services, {"prefix": prefix, "suffix": suffix})
    assert result["success"]
    assert ("\n" in calls[0]["stop"]) is inline
