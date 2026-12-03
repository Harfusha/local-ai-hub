from __future__ import annotations

import unittest
from unittest.mock import patch

from local_ai_hub.services import LocalAIServices
from local_ai_hub.trace_context import scoped_observer
from local_ai_hub import model_capability_matrix as matrix


def _qualified_manifest(_config, *, code_generation_runtime_identity=None):
    identity = code_generation_runtime_identity or {}
    model = identity.get("model", "")
    return {"capabilities": {"code_generation": {
        "state": "green",
        "routes": [{
            "action": "complete_code",
            "purpose": matrix.CODE_GENERATION_PURPOSES["complete_code"],
            "model": model,
            "model_digest": identity.get("model_digest"),
            "provider": identity.get("provider"),
            "runtime_fingerprint": identity.get("runtime_fingerprint"),
            "runtime_closure_sha256": identity.get("runtime_closure_sha256"),
            "output_schema_id": matrix.CODE_GENERATION_OUTPUT_SCHEMAS["complete_code"],
            "prompt_contract_id": matrix.CODE_GENERATION_PROMPT_CONTRACTS["complete_code"],
            "limits": {"max_input_tokens": 10000, "max_output_tokens": 256, "max_context_tokens": 10256},
            "receipt_id": "synthetic-test-receipt",
            "host_fingerprint": "d" * 64,
        }],
    }}}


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
        self.expected_model_identity = None
        self.qualified_models = []

    def qualified_model_identity(self, model, *, deadline=None):
        self.qualified_models.append((model, deadline))
        return {
            "model": model, "provider": "llama.cpp", "model_digest": "a" * 64,
            "runtime_fingerprint": "b" * 64, "runtime_closure_sha256": "c" * 64,
            "session_id": "synthetic-session", "preset_sha256": "e" * 64,
        }

    def request_interruptible(self, _endpoint, payload, *, should_stop, timeout=None,
                              deadline=None, expected_model_identity=None):
        self.model = payload["model"]
        self.expected_model_identity = expected_model_identity
        if self.result.get("error"):
            return self.result
        return {**self.result, "_lah_managed_model_identity": expected_model_identity}


class CaptureObserver:
    def __init__(self):
        self.model_payload = None
        self.output = []

    def model_request(self, payload):
        self.model_payload = payload

    def output_delta(self, text):
        self.output.append(text)


class CompletionModelRoutingTests(unittest.TestCase):
    def setUp(self):
        self.manifest_patch = patch.object(matrix, "load_assist_manifest", side_effect=_qualified_manifest)
        self.manifest_patch.start()
        self.addCleanup(self.manifest_patch.stop)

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
        self.assertEqual(services.runtime.expected_model_identity["model"], "qwen2.5-coder:3b")
        self.assertTrue(all(deadline is not None for _model, deadline in services.runtime.qualified_models))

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
        self.assertEqual(services.runtime.expected_model_identity["model"], "qwen2.5-coder:7b")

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
