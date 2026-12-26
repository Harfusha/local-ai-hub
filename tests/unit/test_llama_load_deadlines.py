from contextlib import nullcontext
import time

import pytest

from local_ai_hub.llama_cpp import LlamaCppRouter


@pytest.mark.parametrize("timeout", [None, 450.0])
def test_model_load_uses_configured_phase_budget(timeout):
    router = object.__new__(LlamaCppRouter)
    router.settings = {"model_load_timeout_seconds": 450}
    router._managed_slot = lambda *_args: nullcontext(True)
    calls = []
    router._ensure_model_once = lambda model, duration, stop, **kw: calls.append((duration, kw["deadline"])) or True
    started = time.monotonic()
    assert router.ensure_model("model", timeout=timeout)
    duration, deadline = calls[0]
    assert duration == 450
    assert 450 <= deadline - started < 451


def test_model_load_never_exceeds_parent_deadline():
    router = object.__new__(LlamaCppRouter)
    router.settings = {"model_load_timeout_seconds": 450}
    router._managed_slot = lambda *_args: nullcontext(True)
    calls = []
    router._ensure_model_once = lambda model, duration, stop, **kw: calls.append(kw["deadline"]) or True
    deadline = time.monotonic() + 2
    assert router.ensure_model("model", deadline=deadline)
    assert calls == [deadline]


@pytest.mark.parametrize("timeout", [float("inf"), float("nan")])
def test_model_load_rejects_nonfinite_budget(timeout):
    router = object.__new__(LlamaCppRouter)
    router.settings = {}
    with pytest.raises(ValueError, match="finite"):
        router.ensure_model("model", timeout=timeout)
