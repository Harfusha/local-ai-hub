"""Deferred service boundary cases; inline fake provider, all state under tmp_path."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.services import LocalAIServices
from local_ai_hub import resilience
from local_ai_hub import services as services_module
from local_ai_hub.http_server import _api_result_http_response


def _service(tmp_path, response):
    config = {
        "server": {"state_dir": str(tmp_path), "request_timeout_seconds": 5},
        "ollama": {"enabled": True},
        "models": {"fast_code": "requested", "general": "alternate", "heavy_code": "heavy", "reasoning": "reason"},
        "hardware": {"profile": "balanced"},
        "_hardware": {"profile": "balanced", "ram": {"total_gb": 32}, "gpus": []},
        "cache": {"generation": False, "embeddings": False},
        "resilience": {"model_fallback_enabled": True, "serve_stale_on_error": True},
        "token_saving": {"compact_responses": False},
    }
    set_operational_mode(tmp_path, "active")
    config["_capability_host_id"] = "test-host"
    from local_ai_hub.model_policy import ModelExecutionPolicy
    from tests.capability_evidence_support import write_generation_evidence
    seed_payload, _profile = ModelExecutionPolicy(config).apply_payload(
        "requested", {"model": "requested", "prompt": "prompt", "system": "system",
                      "stream": False, "keep_alive": "-1",
                      "options": {"num_predict": 64, "temperature": 0.0}},
        role="test", output_tokens=64,
    )
    seed_payload["options"] = dict(seed_payload["options"]) | {"num_gpu": 0, "num_thread": 1}
    write_generation_evidence(config, model_name="requested", source="delegate:test",
                              system="system", payload=seed_payload)
    code_payload, _profile = ModelExecutionPolicy(config).apply_payload(
        "requested", {"model": "requested", "prompt": "", "system": "", "stream": False,
                      "keep_alive": config.get("ollama", {}).get("keep_alive", "-1"),
                      "options": {"num_predict": 64, "temperature": 0.0}},
        role="complete_code", output_tokens=64,
    )
    code_payload["options"] = dict(code_payload["options"]) | {"num_gpu": 0, "num_thread": 1}
    write_generation_evidence(config, model_name="requested", source="complete_code", route={"purpose": "complete_code"},
                              system="", payload=code_payload)

    class Runtime:
        def __init__(self):
            self.calls = []

        def is_online(self):
            return True

        def request(self, endpoint, payload, **kwargs):
            self.calls.append(payload["model"])
            return response

        def execution_identity(self, _model, *, provider, payload):
            return {"model_digest": "a" * 64, "provider": provider, "quantization": "Q4_K_M",
                    "tokenizer_digest": "b" * 64, "template_digest": "c" * 64,
                    "runtime_version": "test-runtime.1", "device": "cpu", "device_kind": "cpu"}

        def model_digest(self, _model):
            return "a" * 64

    class Scheduler:
        def status(self):
            return {}

        def submit(self, model, *, source, execute, **kwargs):
            return execute()

    runtime = Runtime()
    service = LocalAIServices(config, runtime, Scheduler(), MagicMock(), MagicMock(), MagicMock(), RepositoryTools(config))
    original_generate = service._generate
    def generate(model, prompt, system, max_tokens, temperature, *args, **kwargs):
        source = str(kwargs.get("source", "delegate:test"))
        role = source.rsplit(":", 1)[-1].lower()
        output_limit = max(64, int(max_tokens))
        seed = {"model": model, "prompt": prompt, "system": system, "stream": False,
                "keep_alive": config.get("ollama", {}).get("keep_alive", "-1"),
                "options": {"num_predict": output_limit, "temperature": float(temperature)}}
        if kwargs.get("raw") is True:
            seed.update(raw=True, think=False)
        if kwargs.get("stop") is not None:
            seed["options"]["stop"] = list(kwargs["stop"])
        if kwargs.get("format") is not None:
            seed["format"] = kwargs["format"]
        qualified_payload, _profile = service.model_policy.apply_payload(
            model, seed, role=role, output_tokens=output_limit,
        )
        qualified_payload = dict(qualified_payload)
        qualified_payload["options"] = dict(qualified_payload.get("options", {})) | {"num_gpu": 0, "num_thread": 1}
        write_generation_evidence(
            service.config, model_name=model, source=source,
            system=system, payload=qualified_payload, route=kwargs.get("route"),
        )
        return original_generate(model, prompt, system, max_tokens, temperature, *args, **kwargs)
    service._generate = generate
    service.stale_generation_cache = MagicMock()
    service.stale_generation_cache.get.return_value = {"success": True, "text": "STALE"}
    return service, runtime


def test_open_model_circuits_return_retryable_failure_without_backend_call(tmp_path):
    service, runtime = _service(tmp_path, {"done": True, "response": "unused"})
    service.stale_generation_cache.get.return_value = None
    service.breakers.allow = lambda _key: False

    result = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5)

    assert result["success"] is False
    assert result["terminal"] is False
    assert result["retryable"] is True
    assert result["error_code"] == "model_circuit_open"
    assert result["retry_after_seconds"] == service.breakers.cooldown_seconds
    assert runtime.calls == []


@pytest.mark.parametrize("interruption", ["preempted", "admission_paused"])
def test_neutral_interruption_releases_half_open_probe(tmp_path, monkeypatch, interruption):
    service, runtime = _service(tmp_path, {"done": True, "response": "healthy"})
    tick = [10.0]
    monkeypatch.setattr(resilience, "time", SimpleNamespace(monotonic=lambda: tick[0]))
    key = "model:requested"
    for _ in range(service.breakers.failure_threshold):
        service.breakers.failure(key)
    tick[0] += service.breakers.cooldown_seconds + 1.0

    def preempt(*_args, execute, cancel_event, **_kwargs):
        cancel_event.set()
        return execute()

    rejection = {"success": False, "error": "inference admission paused", "error_code": "admission_paused"}
    with monkeypatch.context() as interrupted:
        if interruption == "preempted":
            interrupted.setattr(service.scheduler, "submit", preempt)
        else:
            interrupted.setattr(service, "inference_admission", lambda _action: nullcontext(rejection), raising=False)
        result = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5)

    assert result["success"] is False
    assert runtime.calls == []
    state = service.breakers.status()[key]
    assert state["failures"] == service.breakers.failure_threshold
    assert not state["half_open_probe"]

    recovered = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5)
    assert recovered["success"] is True
    assert runtime.calls == ["requested"]


@pytest.mark.parametrize("state", [{"_lah_partial_response": True}, {"outcome_unknown": True, "cleanup_unconfirmed": True}])
def test_partial_or_unknown_failure_never_replays_another_model_or_stale_cache(tmp_path, state):
    service, runtime = _service(tmp_path, {"error": "provider interrupted", **state})
    result = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5)
    assert not result["success"] and result["terminal"] and not result["retryable"]
    assert all(result[key] for key in state)
    assert runtime.calls == ["requested"]
    service.stale_generation_cache.get.assert_not_called()


def test_recovered_context_provenance_survives_service_boundary_without_caching(tmp_path):
    metadata = {"original_num_ctx": 8192, "effective_num_ctx": 4096, "input_truncated": False}
    service, runtime = _service(tmp_path, {"done": True, "response": "ok", "context_recovery": metadata, "_lah_provider": "llama.cpp-sycl", "_lah_retry_count": 1})
    service.semantic_cache = MagicMock()
    service.semantic_cache.get.return_value = (None, 0.0)
    result = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5,
                               use_cache=True, semantic_query="query")
    assert result["success"] and result["context_recovery"] == metadata
    assert result["_lah_provider"] == "llama.cpp-sycl"
    assert runtime.calls == ["requested"]
    service.stale_generation_cache.set.assert_not_called()
    service.semantic_cache.set.assert_not_called()


def test_length_truncation_never_falls_back_or_populates_caches(tmp_path):
    service, runtime = _service(tmp_path, {"done": True, "response": "partial", "done_reason": "length"})
    cache = MagicMock()
    cache.get.return_value = None
    service.generation_cache.enabled = True
    service.generation_cache.cache = cache
    service.semantic_cache = MagicMock()
    service.semantic_cache.get.return_value = (None, 0.0)
    result = service._generate("requested", "prompt", "system", 64, 0.0, source="delegate:test", priority=5,
                               use_cache=True, semantic_query="query")
    assert result["success"] is False and result["output_truncated"] is True
    assert result["status_code"] == 422
    assert _api_result_http_response(result)[0] == 422
    assert runtime.calls == ["requested"]
    cache.set.assert_not_called()
    service.semantic_cache.set.assert_not_called()
    service.stale_generation_cache.get.assert_not_called()
    service.stale_generation_cache.set.assert_not_called()


def test_complete_code_rejects_length_truncated_completion(tmp_path):
    service, runtime = _service(
        tmp_path, {"done": True, "response": "partial code", "done_reason": "length"}
    )

    result = service.complete_code({"prefix": "def ready():\n", "suffix": "", "max_tokens": 8})

    assert result["success"] is False
    assert result["error_code"] == "model_output_truncated"
    assert result["output_truncated"] is True
    assert result["stop_reason"] == "length"
    assert result["final_response_status"] == "truncated"
    assert result["terminal"] is True and result["retryable"] is False
    assert "completion" not in result
    assert runtime.calls == ["requested"]


def test_complete_code_preserves_terminal_repetition_loop_failure(tmp_path):
    service, runtime = _service(
        tmp_path,
        {
            "error": "model output repetition loop detected",
            "_lah_repetition_loop_detected": True,
            "_lah_retry_count": 2,
            "model": "requested",
            "outcome_unknown": True,
        },
    )

    result = service.complete_code({"prefix": "def ready():\n", "suffix": ""})

    assert result["success"] is False
    assert result["error_code"] == "model_repetition_loop"
    assert result["repetition_loop_detected"] is True
    assert result["outcome_unknown"] is True
    assert result["terminal"] is True and result["retryable"] is False
    assert result["retry_count"] == 2
    assert "completion" not in result
    assert runtime.calls == ["requested"]


def test_complete_code_preserves_uncertain_backend_failure(tmp_path):
    service, _ = _service(tmp_path, {
        "error": "backend timed out after partial output",
        "error_code": "backend_timeout",
        "timed_out": True,
        "outcome_unknown": True,
        "cleanup_unconfirmed": True,
        "_lah_partial_response": True,
        "terminal": True,
        "retryable": False,
    })
    result = service.complete_code({"prefix": "def ready():\n", "suffix": ""})
    assert result["success"] is False
    assert result["error_code"] == "backend_timeout"
    assert all(result[key] is True for key in (
        "timed_out", "outcome_unknown", "cleanup_unconfirmed", "_lah_partial_response", "terminal"
    ))
    assert result["retryable"] is False
    assert "completion" not in result


@pytest.mark.parametrize("state", [{"preempted": True}, {"timed_out": True}])
def test_cancel_and_timeout_do_not_substitute_stale_response(tmp_path, state):
    service, runtime = _service(tmp_path, {"error": "provider stopped", **state})
    result = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5)
    assert not result["success"] and runtime.calls == ["requested"]
    service.stale_generation_cache.get.assert_not_called()


def test_completion_contract_separates_legacy_exact_semantic_and_stale_cache_keys(tmp_path, monkeypatch):
    service, runtime = _service(tmp_path, {"done": True, "response": "fresh"})
    original_hash = services_module.stable_hash
    legacy = {}
    storage = {}
    scopes = []

    def hash_with_legacy_entry(value):
        if isinstance(value, dict) and isinstance(value.get("execution"), dict) and "stream_completion_contract" in value["execution"]:
            scopes.append(dict(value["execution"]))
            previous = {**value, "execution": {**value["execution"], "stream_completion_contract": 2}}
            old_key = original_hash(previous)
            obsolete = {"success": True, "text": "UNSAFE LEGACY", "model": "requested"}
            legacy[old_key] = obsolete
            storage[old_key] = obsolete
        return original_hash(value)

    monkeypatch.setattr(services_module, "stable_hash", hash_with_legacy_entry)
    cache = MagicMock()
    cache.get.side_effect = storage.get
    cache.set.side_effect = lambda key, value: storage.__setitem__(key, value)
    service.generation_cache.enabled = True
    service.generation_cache.cache = cache
    service.semantic_cache = MagicMock()
    service.semantic_cache.get.side_effect = lambda scope, query: (legacy.get(scope), 1.0)
    service.stale_generation_cache.get.side_effect = legacy.get
    result = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5,
                               semantic_query="query")
    assert legacy and scopes and all(scope["stream_completion_contract"] == 3 for scope in scopes)
    assert result["text"] == "fresh" and runtime.calls == ["requested"]
    assert all(value["text"] == "UNSAFE LEGACY" for value in legacy.values())
