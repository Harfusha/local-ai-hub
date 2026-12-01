from __future__ import annotations

import unittest

import pytest

from local_ai_hub.services import LocalAIServices
from local_ai_hub.trace_context import scoped_observer


class CaptureScheduler:
    def submit(self, model, *, source, execute, priority=5, wait_timeout=None, background=False, cancel_event=None):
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


class CaptureObserver:
    def __init__(self):
        self.model_payload = None
        self.output = []

    def model_request(self, payload):
        self.model_payload = payload

    def output_delta(self, text):
        self.output.append(text)


@pytest.mark.parametrize(("hit", "coalesced"), [(False, False), (False, True), (True, False), (True, True)])
def test_code_completion_reports_cache_reads_separately_from_shared_compute(hit, coalesced):
    class OutcomeCache:
        def get_or_compute(self, _key, _compute):
            return {"success": True, "completion": "return 42", "validated": False}, hit, coalesced

    services = object.__new__(LocalAIServices)
    services.config = {"models": {"fast_code": "local-model"}}
    services.generation_cache = OutcomeCache()

    result = services.complete_code({"prefix": "def answer():"})

    assert result["success"] is True
    assert result["completion"] == "return 42"
    assert result["cache_hit"] is hit
    assert result["coalesced"] is coalesced


class CompletionModelRoutingTests(unittest.TestCase):
    def test_code_completion_uses_fast_model_not_preprocessing_model(self):
        services = object.__new__(LocalAIServices)
        services.config = {"models": {
            "background_code": "qwen2.5-coder:0.5b",
            "fast_code": "qwen2.5-coder:3b",
        }}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime()
        services.generation_cache = ImmediateCache()

        result = services.complete_code({"prefix": "def answer():"})

        self.assertEqual(result["model"], "qwen2.5-coder:3b")
        self.assertEqual(services.runtime.model, "qwen2.5-coder:3b")

    def test_code_completion_records_model_request_and_output_in_trace(self):
        services = object.__new__(LocalAIServices)
        services.config = {"models": {"fast_code": "qwen2.5-coder:7b"}}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime({"response": "return 42"})
        services.generation_cache = ImmediateCache()
        observer = CaptureObserver()

        with scoped_observer(observer):
            result = services.complete_code({"prefix": "def answer():"})

        self.assertTrue(result["success"])
        self.assertEqual(observer.model_payload["model"], "qwen2.5-coder:7b")
        self.assertEqual("".join(observer.output), "return 42")

    def test_code_completion_falls_back_to_fast_default(self):
        services = object.__new__(LocalAIServices)
        services.config = {"models": {"background_code": "qwen2.5-coder:0.5b"}}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime()
        services.generation_cache = ImmediateCache()

        result = services.complete_code({"prefix": "def answer():"})

        self.assertEqual(result["model"], "qwen2.5-coder:3b")

    def test_code_completion_rejects_empty_completion(self):
        services = object.__new__(LocalAIServices)
        services.config = {"models": {}}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime({"response": "  "})
        services.generation_cache = ImmediateCache()

        result = services.complete_code({"prefix": "def answer():"})

        self.assertFalse(result["success"])
        self.assertFalse(result.get("completion"))

    def test_code_completion_rejects_null_completion(self):
        services = object.__new__(LocalAIServices)
        services.config = {"models": {}}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime({"response": None})
        services.generation_cache = ImmediateCache()

        result = services.complete_code({"prefix": "def answer():"})

        self.assertFalse(result["success"])
        self.assertFalse(result.get("completion"))

    def test_code_completion_is_not_marked_validated(self):
        services = object.__new__(LocalAIServices)
        services.config = {"models": {}}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime({"response": "return 42"})
        services.generation_cache = ImmediateCache()

        result = services.complete_code({"prefix": "def answer():"})

        self.assertTrue(result["success"])
        self.assertFalse(result["validated"])

    def test_code_completion_reports_unavailable_runtime(self):
        services = object.__new__(LocalAIServices)
        services.config = {"models": {}}
        services.scheduler = CaptureScheduler()
        services.runtime = CaptureRuntime({"error": "runtime unavailable"})
        services.generation_cache = ImmediateCache()

        result = services.complete_code({"prefix": "def answer():"})

        self.assertFalse(result["success"])
        self.assertEqual(result["error"], "runtime unavailable")


if __name__ == "__main__":
    unittest.main()
