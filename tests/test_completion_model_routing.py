from __future__ import annotations

import unittest

import pytest

from local_ai_hub.services import LocalAIServices
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.resilience import CircuitBreakerRegistry
from local_ai_hub.trace_context import scoped_observer


class _PolicyTestServices(LocalAIServices):
    telemetry = None
    tuner = None
    class _Artifacts:
        def compact(self, result, **_kwargs):
            return result

    artifacts = _Artifacts()
    class _StaleCache:
        def get(self, _key):
            return None

        def set(self, _key, _value):
            pass

    stale_generation_cache = _StaleCache()

    @property
    def breakers(self):
        if "_test_breakers" not in self.__dict__:
            self._test_breakers = CircuitBreakerRegistry()
        return self._test_breakers

    @property
    def model_policy(self):
        return ModelExecutionPolicy(self.config)


class CaptureScheduler:
    def submit(self, model, *, source, execute, priority=5, wait_timeout=None, background=False, cancel_event=None, **_kwargs):
        self.model = model
        self.source = source
        self.priority = priority
        return execute()


class ImmediateCache:
    def get_or_compute(self, _key, compute):
        return compute(), False, False


class CaptureRuntime:
    def __init__(self, result=None):
        self.result = result or {"response": "completion"}

    def request(self, _endpoint, payload, timeout=None):
        self.model = payload["model"]
        return self.result

    def request_stream(self, endpoint, payload, on_chunk, **kwargs):
        result = self.request(endpoint, payload)
        if result.get("response"):
            on_chunk(result["response"])
        return result


class CaptureObserver:
    def __init__(self):
        self.model_payload = None
        self.output = []

    def model_request(self, payload):
        self.model_payload = payload

    def output_delta(self, text):
        self.output.append(text)


def test_completion_preserves_full_prefix_and_suffix():
    class PromptRuntime(CaptureRuntime):
        def request(self, endpoint, payload, timeout=None):
            self.prompt = payload["prompt"]
            return super().request(endpoint, payload, timeout)

    services = object.__new__(_PolicyTestServices)
    services.config = {"models": {"fast_code": "qwen2.5-coder:7b"}}
    services.scheduler = CaptureScheduler()
    services.runtime = PromptRuntime()
    services.generation_cache = ImmediateCache()
    prefix, suffix = "p" * 3500, "s" * 1800
    result = services.complete_code({"prefix": prefix, "suffix": suffix})
    assert result["success"] is True
    assert services.runtime.prompt == f"<|fim_prefix|>{prefix}<|fim_suffix|>{suffix}<|fim_middle|>"


@pytest.mark.parametrize("args", [{"prefix": None}, {"suffix": 4}, {"max_tokens": True},
                                 {"max_tokens": 0}, {"max_tokens": 257}])
def test_completion_rejects_invalid_input_before_dispatch(args):
    services = object.__new__(_PolicyTestServices)
    services.config = {}
    result = services.complete_code(args)
    assert result["error_code"] == "invalid_request"
    assert result["terminal"] is True


def test_completion_respects_small_requested_output_limit():
    class LimitRuntime(CaptureRuntime):
        def request(self, endpoint, payload, timeout=None):
            self.limit = payload["options"]["num_predict"]
            return super().request(endpoint, payload, timeout)

    services = object.__new__(_PolicyTestServices)
    services.config = {"models": {"fast_code": "local-model"}}
    services.scheduler = CaptureScheduler()
    services.runtime = LimitRuntime()
    services.generation_cache = ImmediateCache()
    assert services.complete_code({"prefix": "x", "max_tokens": 1})["success"] is True
    assert services.runtime.limit == 1


@pytest.mark.parametrize(("hit", "coalesced"), [(False, False), (False, True), (True, False), (True, True)])
def test_code_completion_reports_cache_reads_separately_from_shared_compute(hit, coalesced):
    class OutcomeCache:
        def get_or_compute(self, _key, _compute):
            return {"success": True, "text": "return 42", "response": "return 42"}, hit, coalesced

    services = object.__new__(_PolicyTestServices)
    services.config = {"models": {"fast_code": "local-model"}}
    services.generation_cache = OutcomeCache()

    result = services.complete_code({"prefix": "def answer():"})

    assert result["success"] is True
    assert result["completion"] == "return 42"
    assert result["cache_hit"] is hit
    assert result["coalesced"] is coalesced


class CompletionModelRoutingTests(unittest.TestCase):
    def test_code_completion_uses_fast_model_not_preprocessing_model(self):
        services = object.__new__(_PolicyTestServices)
        services.config = {"models": {
            "background_code": "qwen2.5-coder:0.5b",
            "fast_code": "qwen2.5-coder:7b",
        }}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime()
        services.generation_cache = ImmediateCache()

        result = services.complete_code({"prefix": "def answer():"})

        self.assertEqual(result["model"], "qwen2.5-coder:7b")
        self.assertEqual(services.runtime.model, "qwen2.5-coder:7b")

    def test_code_completion_records_model_request_and_output_in_trace(self):
        services = object.__new__(_PolicyTestServices)
        services.config = {"models": {"fast_code": "qwen2.5-coder:7b"}}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime({"response": "return 42"})
        services.generation_cache = ImmediateCache()
        observer = CaptureObserver()

        with scoped_observer(observer):
            result = services.complete_code({"prefix": "def answer():"})

        self.assertTrue(result["success"], result)
        self.assertEqual(observer.model_payload["model"], "qwen2.5-coder:7b")
        self.assertEqual("".join(observer.output), "return 42")

    def test_code_completion_uses_primary_when_fast_role_is_missing(self):
        services = object.__new__(_PolicyTestServices)
        services.config = {"models": {"background_code": "background", "primary": "qwen2.5-coder:7b"}}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime()
        services.generation_cache = ImmediateCache()

        result = services.complete_code({"prefix": "def answer():"})

        self.assertEqual(result["model"], "qwen2.5-coder:7b")

    def test_code_completion_rejects_empty_completion(self):
        services = object.__new__(_PolicyTestServices)
        services.config = {"models": {"fast_code": "fixture"}}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime({"response": "  "})
        services.generation_cache = ImmediateCache()

        result = services.complete_code({"prefix": "def answer():"})

        self.assertFalse(result["success"])
        self.assertFalse(result.get("completion"))

    def test_code_completion_rejects_null_completion(self):
        services = object.__new__(_PolicyTestServices)
        services.config = {"models": {"fast_code": "fixture"}}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime({"response": None})
        services.generation_cache = ImmediateCache()

        result = services.complete_code({"prefix": "def answer():"})

        self.assertFalse(result["success"])
        self.assertFalse(result.get("completion"))

    def test_code_completion_is_not_marked_validated(self):
        services = object.__new__(_PolicyTestServices)
        services.config = {"models": {"fast_code": "fixture"}}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime({"response": "return 42"})
        services.generation_cache = ImmediateCache()

        result = services.complete_code({"prefix": "def answer():"})

        self.assertTrue(result["success"])
        self.assertFalse(result["validated"])

    def test_code_completion_reports_unavailable_runtime(self):
        services = object.__new__(_PolicyTestServices)
        services.config = {"models": {"fast_code": "fixture"}}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime({"error": "runtime unavailable"})
        services.generation_cache = ImmediateCache()

        result = services.complete_code({"prefix": "def answer():"})

        self.assertFalse(result["success"])
        self.assertIn("runtime unavailable", result["error"])


if __name__ == "__main__":
    unittest.main()
