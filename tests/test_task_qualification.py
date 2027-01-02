from __future__ import annotations

from copy import deepcopy
from contextlib import nullcontext
import hashlib
import json
import platform
from types import SimpleNamespace

import pytest

from capability_evidence_support import config, identity, model, perf
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.benchmark import HardwareBenchmarkRunner
from local_ai_hub.model_capability_matrix import execution_settings_identity, load_execution_manifest
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.preprocess_contract import FILE_CARD_PROMPT_VERSION
from local_ai_hub.task_qualification import (
    BackendMemorySampler, _ollama_load_state, _validated_suite, evaluate_task_qualification, persist_task_qualification,
    profile_evidence_rows, run_task_cases,
)


def test_cleanup_observation_requires_complete_unambiguous_inventory():
    from local_ai_hub.task_qualification import _observed_model_unloaded

    digest = "a" * 64
    assert _observed_model_unloaded({"complete": True, "models": []}, digest)
    assert _observed_model_unloaded({"complete": True, "models": [{"digest": "b" * 64}]}, digest)
    assert not _observed_model_unloaded({"complete": True, "models": [{"digest": "sha256:" + digest}]}, digest)
    assert not _observed_model_unloaded({"complete": False, "models": []}, digest)
    assert not _observed_model_unloaded({"complete": True, "models": [{}]}, digest)


@pytest.mark.parametrize(("rows", "complete", "expected"), [
    ([{"backend": "ollama", "name": "alias", "digest": "a" * 64, "context_length": 4096}], True, "warm"),
    ([{"backend": "ollama", "name": "requested", "digest": "b" * 64, "context_length": 4096}], True, "cold"),
    ([{"backend": "ollama", "name": "requested", "digest": "a" * 64, "context_length": 2048}], True, "cold"),
    ([{"backend": "ollama", "name": "requested", "digest": "a" * 64}], True, "unknown"),
    ([], False, "unknown"),
    ([], True, "cold"),
])
def test_ollama_load_state_requires_fresh_digest_and_context(rows, complete, expected):
    runtime = SimpleNamespace(
        model_digest=lambda model, **kwargs: "a" * 64 if kwargs.get("force_refresh") else None,
        native_ollama_metadata=lambda *_, **kwargs: {"complete": complete, "models": rows},
    )
    assert _ollama_load_state(runtime, "requested", 4096, 123.0) == expected


def test_ollama_load_state_uses_native_origin_through_tiered_runtime():
    from local_ai_hub.ollama import OllamaRuntime
    from local_ai_hub.tiered_ollama import TieredOllamaRuntime

    native = object.__new__(OllamaRuntime)
    native.config = {"ollama": {"enabled": True}}
    native.basalt = SimpleNamespace(supports=lambda _: True, model_digest=lambda _: "b" * 64)
    native.request = lambda endpoint, **_: {"models": [{"name": "requested", "digest": "a" * 64}]}
    native._request_json_interruptible = lambda endpoint, *_, **__: {"models": [
        {"name": "warm-alias", "digest": "a" * 64, "context_length": 4096}
    ]} if endpoint == "/api/ps" else {}
    tiered = object.__new__(TieredOllamaRuntime)
    tiered._runtime_for_model = lambda _: ("fast", native, None)
    tiered.loaded_model_inventory = lambda **_: pytest.fail("must use selected origin, not aggregate inventory")
    assert tiered.model_digest("requested", force_refresh=True) == "b" * 64
    assert _ollama_load_state(tiered, "requested", 4096, 123.0) == "warm"


def test_ollama_load_state_rejects_rebinding_during_inventory():
    digests = iter(("a" * 64, "b" * 64))
    runtime = SimpleNamespace(
        model_digest=lambda *_, **__: next(digests),
        native_ollama_metadata=lambda *_, **__: {"models": [
            {"backend": "ollama", "name": "warm-alias", "digest": "a" * 64, "context_length": 4096}
        ]},
    )
    assert _ollama_load_state(runtime, "requested", 4096, 123.0) == "unknown"


def test_native_metadata_bypasses_managed_show_and_routes_by_model():
    from local_ai_hub.ollama import OllamaRuntime
    from local_ai_hub.tiered_ollama import TieredOllamaRuntime

    native = object.__new__(OllamaRuntime)
    native.config = {"ollama": {"enabled": True}}
    native.basalt = SimpleNamespace(supports=lambda _: True)
    calls = []
    native._request_json_interruptible = lambda endpoint, payload, **kw: (
        calls.append((endpoint, payload, kw)) or {"origin": "ollama"}
    )
    tiered = object.__new__(TieredOllamaRuntime)
    tiered._runtime_for_model = lambda model: ("smart", native, None) if model == "shared" else ("", None, None)
    assert tiered.native_ollama_metadata("shared", "/api/show", timeout=1, deadline=123) == {"origin": "ollama"}
    assert calls == [("/api/show", {"model": "shared"},
                      {"timeout": 1, "should_stop": None, "deadline": 123, "single_attempt": True})]
    assert "error" in tiered.native_ollama_metadata("missing", "/api/tags", timeout=1)
    with pytest.raises(ValueError):
        native.native_ollama_metadata("shared", "/api/generate", timeout=1)


def test_native_ollama_stream_forces_single_transport_attempt():
    from local_ai_hub.ollama import OllamaRuntime
    native = object.__new__(OllamaRuntime)
    native._request_stream_tracked = lambda *args, **kwargs: kwargs
    options = native.request_stream("/api/generate", {"model": "shared"}, None, force_ollama=True)
    assert options["force_ollama"] is True
    assert options["single_attempt"] is True


@pytest.mark.parametrize("context,digest,vram,accepted", [
    (4096, "a" * 64, 40, True), (2048, "a" * 64, 40, False),
    (4096, "b" * 64, 40, False), (4096, "a" * 64, 101, False),
])
def test_qualification_placement_accepts_only_matching_native_alias(context, digest, vram, accepted):
    from local_ai_hub.task_qualification import _PreparedRuntime
    prepared = object.__new__(_PreparedRuntime)
    prepared.native_identity = None
    prepared.payload = {"model": "requested", "options": {"num_ctx": 4096}}
    prepared.deadline = SimpleNamespace(deadline=123.0)
    prepared.runtime = SimpleNamespace(
        model_digest=lambda *_, **__: "a" * 64,
        native_ollama_metadata=lambda *_, **__: {"models": [{"name": "alias", "digest": digest,
            "context_length": context, "size": 100, "size_vram": vram}]},
    )
    rows = prepared.loaded_model_details(force_refresh=True)
    assert bool(rows) is accepted
    if accepted:
        assert rows[0]["name"] == "requested" and rows[0]["resident_name"] == "alias"
        assert rows[0]["vram_bytes"] == 40 and rows[0]["placement_observed"] is True


def test_qualification_placement_rejects_rebinding_and_ambiguous_devices():
    from local_ai_hub.task_qualification import _PreparedRuntime
    prepared = object.__new__(_PreparedRuntime)
    prepared.native_identity = None
    prepared.payload = {"model": "requested", "options": {"num_ctx": 4096}}
    prepared.deadline = SimpleNamespace(deadline=123.0)
    digests = iter(("a" * 64, "b" * 64))
    rows = [{"name": "alias", "digest": "a" * 64, "context_length": 4096, "size": 100, "size_vram": 40}]
    prepared.runtime = SimpleNamespace(model_digest=lambda *_, **__: next(digests),
                                       native_ollama_metadata=lambda *_, **__: {"models": rows})
    assert prepared.loaded_model_details() == []
    prepared.runtime.model_digest = lambda *_, **__: "a" * 64
    rows.append({**rows[0], "name": "other", "size_vram": 0})
    assert prepared.loaded_model_details() == []
    prepared.runtime.native_ollama_metadata = lambda *_, **__: {"complete": False, "models": rows[:1]}
    assert prepared.loaded_model_details() == []


@pytest.mark.parametrize("vram,kind", [(0, "cpu"), (40, "gpu")])
def test_qualification_benchmark_records_verified_native_alias_placement(tmp_path, monkeypatch, vram, kind):
    engine = runner(tmp_path)
    original = engine.runtime.native_ollama_metadata

    def metadata(model, endpoint, **kwargs):
        if endpoint == "/api/ps":
            return {"models": [{"name": "resident-alias", "digest": "a" * 64,
                                "context_length": 4096, "size": 100, "size_vram": vram}]}
        return original(model, endpoint, **kwargs)

    monkeypatch.setattr(engine.runtime, "native_ollama_metadata", metadata)
    # Match the context actually selected by the production policy.
    context = engine.runtime.model_policy.profile("small:1.5b", role="fast").num_ctx

    def selected_metadata(model, endpoint, **kwargs):
        value = metadata(model, endpoint, **kwargs)
        if endpoint == "/api/ps":
            value["models"][0]["context_length"] = context
        return value

    monkeypatch.setattr(engine.runtime, "native_ollama_metadata", selected_metadata)
    report = run_task_cases(engine, suite(1), model="small:1.5b", timeout_seconds=30, max_calls=1, calibrate_cold=False)
    measured = report["cases"][0]["measurement"]
    assert measured["observed_device_kind"] == kind
    assert measured["vram_required_bytes"] == vram
    assert measured["vram_required_source"] == "loaded_model_details"


def test_native_ollama_stream_reaches_origin_with_managed_name_collision():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from local_ai_hub.ollama import OllamaRuntime

    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path == "/api/ps"
            body = b'{"models":[]}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            received.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            body = b'{"response":"ok","done":true,"eval_count":1}\n'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        runtime = object.__new__(OllamaRuntime)
        runtime.config = {"ollama": {"enabled": True}}
        runtime.base_url = f"http://127.0.0.1:{server.server_port}"
        runtime.timeout = 3
        runtime.basalt = SimpleNamespace(supports=lambda _: True,
                                         request_stream=lambda *a, **k: pytest.fail("managed dispatch"))
        result = runtime.request_stream("/api/generate", {"model": "shared", "prompt": "test"}, None,
                                        force_ollama=True)
        assert result.get("response") == "ok", result
        assert len(received) == 1 and received[0][0] == "/api/generate"
        assert received[0][1]["model"] == "shared"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def suite(count=20, *, latency_budget_ms=30_000):
    scope = {"task_kind": "classify", "purpose": "log_level", "language": "en",
             "domain": "general", "modality": "text", "output_schema_id": "bounded_assist.classify.v1",
             "max_output_tokens": 128}
    if latency_budget_ms is not None:
        scope["latency_budget_ms"] = latency_budget_ms
    return {
        "schema": "task_qualification_suite.v1", "suite_version": "test-1",
        "scope": scope,
        "cases": [{"id": f"case-{i}", "group": f"repo-{i % 2}", "text": f"ERROR item {i}",
                   "labels": ["ERROR", "INFO"], "expected": {"label": "ERROR"}} for i in range(count)],
    }


def preprocess_suite():
    from local_ai_hub.preprocess_contract import FILE_CARD_OUTPUT_SCHEMA_ID, FILE_CARD_PROMPT_VERSION, FILE_CARD_SYSTEM
    return {
        "schema": "task_qualification_suite.v1", "suite_version": "prep-test-1",
        "scope": {
            "task_kind": "preprocess", "purpose": "file_card", "language": "en",
            "domain": "code", "modality": "text", "output_schema_id": FILE_CARD_OUTPUT_SCHEMA_ID,
            "prompt_contract_id": FILE_CARD_PROMPT_VERSION,
            "max_output_tokens": 3072, "system": FILE_CARD_SYSTEM,
        },
        "cases": [{
            "id": f"file-{index}", "group": f"repo-{index % 2}",
            "text": f"FILE: src/module_{index}.py\n\nCURRENT SOURCE (authority):\ndef run_{index}(): return {index}",
            "evidence_paths": [f"src/module_{index}.py"],
            "expected": {"purpose": f"Returns {index}"},
        } for index in range(2)],
    }


class FakeRuntime:
    base_url = "http://127.0.0.1:11434"

    def __init__(self):
        self.config = {**config(), "models": {"fast_code": "small:1.5b"},
                       "model_execution": {"fast": {"context_tokens": 4096, "max_context_tokens": 4096,
                                                    "context_reserve_tokens": 1024}}}
        self.model_policy = ModelExecutionPolicy(self.config)
        self.calls = []
        self.installed = True
        self.digest = "a" * 64
        self.model_name = "small:1.5b"
        self.response = {"label": "ERROR", "spans": ["ERROR"]}
        self.generating = False

    def native_ollama_metadata(self, model, endpoint, **_kwargs):
        if endpoint == "/api/ps":
            generated = self.generating
            return {"complete": True, "models": [{"name": self.model_name, "digest": self.digest,
                    "context_length": 4096, "size": 600_000_000, "size_vram": 0}] if generated else []}
        return self.request(endpoint, {"model": model} if endpoint == "/api/show" else None)

    def request(self, endpoint, payload=None, **_kwargs):
        self.calls.append((endpoint, payload))
        if endpoint == "/api/tags":
            return {"models": [{"name": self.model_name, "digest": "sha256:" + self.digest,
                                "size": 500_000_000}] if self.installed else []}
        if endpoint == "/api/show":
            return {"template": "test actual chat template", "details": {"quantization_level": "Q4_K_M"},
                    "model_info": {"qwen.context_length": 8192, "tokenizer.ggml.model": "gpt2"}}
        if endpoint == "/api/version":
            return {"version": "test-runtime-1"}
        raise AssertionError(endpoint)

    def request_stream(self, endpoint, payload, callback, **_kwargs):
        self.calls.append((endpoint, payload))
        on_request_attempt = _kwargs.get("on_request_attempt")
        if callable(on_request_attempt):
            on_request_attempt(1.0, False, "http_redirect")
            on_request_attempt(2.0, True, "")
        self.generating = True
        try:
            callback(json.dumps(self.response))
        finally:
            self.generating = False
        return {"success": True, "eval_count": 12, "load_duration": 200_000_000,
                "eval_duration": 30_000_000, "prompt_eval_count": 140, "prompt_eval_duration": 2_000_000}

    def model_digest(self, model, **_kwargs):
        return self.digest

    def loaded_model_details(self, **_kwargs):
        return [{"name": self.model_name, "size_bytes": 600_000_000, "vram_bytes": 0,
                 "placement_observed": True}]

    def loaded_model_inventory(self, **_kwargs):
        return {"complete": True, "models": []}


class FakeScheduler:
    max_caller_wait_timeout = 60.0

    def __init__(self):
        self.calls = []

    def submit(self, model, **kwargs):
        self.calls.append((model, kwargs))
        return kwargs["execute"]()


def runner(tmp_path):
    runtime = FakeRuntime()
    return HardwareBenchmarkRunner(tmp_path / "benchmark.json", runtime=runtime,
                                    scheduler=FakeScheduler(), config=runtime.config)


def recorded_run(count=40):
    return {
        "schema": "task_qualification_run.v1", "run_id": "recorded-test", "suite_version": "1",
        "inventory": model(), "scope": {"task_kind": "classify", "purpose": "log_level",
            "language": "en", "domain": "general", "modality": "text",
            "output_schema_id": "bounded_assist.classify.v1", "max_output_tokens": 128,
            "latency_budget_ms": 1800},
        "requested_case_count": count, "complete": True, "identity_recheck": "matched",
        "profile": "cpu", "host_id": "test-host",
        "measurement_mode": "live", "observed_hardware_profile": "cpu",
        "hardware_fingerprint": "synthetic-test-hardware", "hardware": {"os": "test", "cpu": {"name": "fixture"}},
        "cases": [{"id": f"case-{i}", "group": f"repo-{i % 2}", "source_hash": f"hash-{i}",
                   "expected": {"label": "ERROR"}, "output": {"label": "ERROR"},
                   "execution": identity(), "measurement_kind": "live", "success": True,
                   "source_shape_valid": True, "executed_tools": [], "input_tokens": 256,
                   "transport_dispatches": {"status": "observed", "count": 1},
                   "output_limit": 128, "num_ctx": 4096, "label_count": 2}
                  for i in range(count)],
        "host_measurements": [{**perf(), "latency_budget_ms": 1800,
            "task_kind": "classify", "purpose": "log_level", "language": "en",
            "output_schema_id": "bounded_assist.classify.v1",
            "receipt_id": "task-eval-recorded-test",
            "qualification_receipt_id": "task-eval-recorded-test"}],
    }


def test_qualification_accepts_ollama_implicit_latest_without_weakening_digest_check(tmp_path, monkeypatch):
    engine = runner(tmp_path)
    engine.runtime.model_name = "small:latest"
    report = run_task_cases(engine, suite(1), model="small", timeout_seconds=30, max_calls=1)
    assert report["identity_recheck"] == "matched"
    assert report["complete"]

    original = engine.runtime.request
    calls = 0

    def request(endpoint, payload=None, **kwargs):
        nonlocal calls
        result = original(endpoint, payload, **kwargs)
        if endpoint == "/api/tags":
            calls += 1
            if calls > 1:
                result["models"][0]["digest"] = "b" * 64
        return result

    monkeypatch.setattr(engine.runtime, "request", request)
    changed = run_task_cases(engine, suite(1), model="small", timeout_seconds=30, max_calls=1)
    assert changed["identity_recheck"] == "changed"
    assert not changed["complete"]


@pytest.mark.parametrize("changed", ["template", "version", "digest", "unavailable"])
def test_qualification_rejects_identity_change_at_end(tmp_path, monkeypatch, changed):
    engine = runner(tmp_path)
    original = engine.runtime.request
    counts = {}

    def request(endpoint, payload=None, **kwargs):
        counts[endpoint] = counts.get(endpoint, 0) + 1
        result = original(endpoint, payload, **kwargs)
        if counts[endpoint] > 1:
            if changed == "template" and endpoint == "/api/show":
                result["template"] = "changed template"
            if changed == "version" and endpoint == "/api/version":
                result["version"] = "changed version"
            if changed == "digest" and endpoint == "/api/tags":
                result["models"][0]["digest"] = "b" * 64
            if changed == "unavailable" and endpoint == "/api/show":
                raise OSError("backend unavailable")
        return result

    monkeypatch.setattr(engine.runtime, "request", request)
    report = run_task_cases(engine, suite(1), model="small:1.5b", timeout_seconds=30, max_calls=1)
    assert not report["complete"]
    assert report["identity_recheck"] == ("unavailable" if changed == "unavailable" else "changed")
    assert report["host_measurements"] == []


def test_qualification_requires_final_identity_recheck():
    run = recorded_run()
    run.pop("identity_recheck")
    result = evaluate_task_qualification(run, reviewed=True)
    assert not result["quality_eligible"]
    assert "execution_identity_not_reconfirmed" in result["qualification"]["ineligibility_reasons"]


def test_live_adapter_runs_same_prompt_contract_through_existing_scheduler(tmp_path):
    engine = runner(tmp_path)
    report = run_task_cases(engine, suite(2), model="small:1.5b", timeout_seconds=30, max_calls=2)
    assert len(engine.scheduler.calls) == 2
    payloads = [payload for endpoint, payload in engine.runtime.calls if endpoint == "/api/generate"]
    assert len(payloads) == 2
    assert all(payload["keep_alive"] == 0 for payload in payloads)
    assert all(payload["think"] is False and payload["format"] == "json" for payload in payloads)
    assert all(payload["options"]["num_predict"] == 128 for payload in payloads)
    assert all("source_text" in payload["prompt"] for payload in payloads)
    from local_ai_hub.service_bounded_assist import BOUNDED_ASSIST_PROMPT_CONTRACT
    assert report["inventory"]["prompt_contract"] == BOUNDED_ASSIST_PROMPT_CONTRACT
    assert report["inventory"]["model_digest"] == "a" * 64
    assert report["inventory"]["execution_settings_hash"] == execution_settings_identity(payloads[0])
    assert report["complete"] is True
    assert report["qualified"] is False
    assert report["operator_reviewed"] is False
    assert all(row["transport_dispatches"] == {"status": "unknown", "count": None}
               for row in report["cases"])
    assert evaluate_task_qualification(report, reviewed=True)["quality_eligible"] is False


def test_qualification_records_actual_transport_dispatches_separately(tmp_path):
    engine = runner(tmp_path)
    engine.runtime._supports_http_attempt_telemetry = True

    report = run_task_cases(engine, suite(1), model="small:1.5b", timeout_seconds=30, max_calls=1)

    assert report["cases"][0]["transport_dispatches"] == {"status": "observed", "count": 2}


def test_qualification_dispatch_and_digest_use_native_ollama(tmp_path, monkeypatch):
    engine = runner(tmp_path)
    stream, digest = engine.runtime.request_stream, engine.runtime.model_digest
    observed = {"dispatch": False, "digest": False}

    def native_stream(*args, **kwargs):
        assert kwargs["force_ollama"] is True
        observed["dispatch"] = True
        return stream(*args, **kwargs)

    def native_digest(*args, **kwargs):
        assert kwargs["native_ollama"] is True
        observed["digest"] = True
        return digest(*args, **kwargs)

    monkeypatch.setattr(engine.runtime, "request_stream", native_stream)
    monkeypatch.setattr(engine.runtime, "model_digest", native_digest)
    run_task_cases(engine, suite(1), model="small:1.5b", timeout_seconds=30, max_calls=1)
    assert observed == {"dispatch": True, "digest": True}


def test_preprocess_suite_accepts_exact_model_metadata_contract():
    scope, cases = _validated_suite(preprocess_suite(), 2)

    assert scope["task_kind"] == "preprocess"
    assert scope["output_schema_id"] == "preprocess.file-card.v9"
    assert scope["max_output_tokens"] == 3072
    assert len(cases) == 2


def test_preprocess_suite_rejects_previous_v9_prompt_contract():
    suite = preprocess_suite()
    suite["scope"]["prompt_contract_id"] = "file-card-v9"

    with pytest.raises(ValueError, match="exact task prompt contract"):
        _validated_suite(suite, 2)


def test_code_generation_suite_is_rejected_before_provider_dispatch(tmp_path):
    engine = runner(tmp_path)
    unsupported = suite(1)
    unsupported["scope"]["task_kind"] = "code_generation"

    with pytest.raises(ValueError, match="live adapter supports"):
        run_task_cases(engine, unsupported, model="small:1.5b", timeout_seconds=30, max_calls=1)

    assert engine.runtime.calls == []


def test_preprocess_evaluation_uses_q4_metadata_and_production_schema_without_tag_suffix(tmp_path):
    from local_ai_hub.preprocess import FILE_CARD_GENERATION_SCHEMA
    engine = runner(tmp_path)
    engine.runtime.model_name = "fixture-preprocess:final"
    engine.runtime.config["model_execution"]["fast"].update(context_tokens=8192, max_context_tokens=8192)
    engine.runtime.model_policy = ModelExecutionPolicy(engine.runtime.config)
    engine.runtime.response = {
        "purpose": "Returns a value", "symbols": ["run_0"], "dependencies": [],
        "side_effects": [], "risks": [], "tests": [], "keywords": ["return"],
        "evidence": [], "epistemic_class": "llm_enriched", "confidence": 0.9,
    }
    report = run_task_cases(engine, preprocess_suite(), model=engine.runtime.model_name, timeout_seconds=30, max_calls=2)

    payloads = [payload for endpoint, payload in engine.runtime.calls if endpoint == "/api/generate"]
    assert len(payloads) == 2, [(row.get("success"), row["measurement"].get("error"),
                                row["measurement"].get("error_code"), row["measurement"].get("status"))
                               for row in report["cases"]]
    assert all(payload["model"] == "fixture-preprocess:final" for payload in payloads)
    assert all(payload["format"] == FILE_CARD_GENERATION_SCHEMA for payload in payloads)
    assert report["inventory"]["quantization"] == "Q4_K_M"
    assert report["inventory"]["prompt_contract"] == hashlib.sha256(
        report["scope"]["system"].encode("utf-8")
    ).hexdigest()
    assert report["scope"]["prompt_contract_id"] == FILE_CARD_PROMPT_VERSION
    assert all(row["source_shape_valid"] for row in report["cases"])


def test_call_budget_and_installed_identity_are_checked_before_inference(tmp_path):
    engine = runner(tmp_path)
    with pytest.raises(ValueError, match="call budget"):
        run_task_cases(engine, suite(3), model="small:1.5b", timeout_seconds=30, max_calls=2)
    assert engine.runtime.calls == []
    engine.runtime.installed = False
    with pytest.raises(ValueError, match="already be installed"):
        run_task_cases(engine, suite(1), model="small:1.5b", timeout_seconds=30, max_calls=1)
    assert engine.scheduler.calls == []
    assert not any(endpoint == "/api/pull" for endpoint, _ in engine.runtime.calls)


@pytest.mark.parametrize("value", [True, 0, -1, None, float("nan"), float("inf"), 10 ** 10000],
                         ids=["bool", "zero", "negative", "none", "nan", "infinite", "overflow"])
def test_invalid_suite_latency_budget_is_rejected_before_inference(tmp_path, value):
    engine = runner(tmp_path)
    request = suite(1)
    request["scope"]["latency_budget_ms"] = value
    with pytest.raises(ValueError, match="latency_budget_ms"):
        run_task_cases(engine, request, model="small:1.5b", timeout_seconds=30, max_calls=1)
    assert engine.runtime.calls == []


@pytest.mark.parametrize("schema", [None, "bounded_assist.extract.v1"])
def test_suite_requires_the_exact_task_output_schema(schema):
    request = suite(1)
    request["scope"]["output_schema_id"] = schema
    with pytest.raises(ValueError, match="output schema"):
        _validated_suite(request, 1)


@pytest.mark.parametrize("count", [2, 40])
def test_evaluation_physical_calls_share_explicit_budget_and_cannot_retry(tmp_path, monkeypatch, count):
    from local_ai_hub.request_budget import BudgetExceededError, current_execution_budget
    engine = runner(tmp_path)
    original = engine.runtime.request_stream
    ledgers = []

    def attempted_retry(endpoint, payload, callback, **kwargs):
        ledger = current_execution_budget()
        assert ledger is not None
        ledgers.append(ledger)
        with pytest.raises(BudgetExceededError, match="retries"):
            ledger.reserve(payload["model"], 10, 10, retry=True)
        return original(endpoint, payload, callback, **kwargs)

    monkeypatch.setattr(engine.runtime, "request_stream", attempted_retry)
    report = run_task_cases(engine, suite(count), model="small:1.5b", timeout_seconds=30, max_calls=count)
    assert len(ledgers) == count and all(ledger is ledgers[0] for ledger in ledgers)
    assert report["execution_budget"]["usage"]["model_calls"] == count
    assert report["execution_budget"]["usage"]["physical_calls"] == count
    assert report["execution_budget"]["limits"]["max_model_calls"] == count
    assert report["execution_budget"]["limits"]["max_retries"] == 0
    assert report["qualified"] is False


def test_explicit_evaluation_authorizes_only_reserved_transport_and_clears_context(tmp_path, monkeypatch):
    from local_ai_hub.execution_admission import admit_transport
    engine = runner(tmp_path)
    engine.runtime.config["_execution_manifest"] = {"schema_version": 2, "tasks": {}}
    original = engine.runtime.request_stream
    observed = []

    def guarded_request(endpoint, payload, callback, **kwargs):
        assert admit_transport(engine.runtime, endpoint, payload, provider="ollama") is None
        changed = {**payload, "prompt": payload["prompt"] + " changed"}
        assert admit_transport(engine.runtime, endpoint, changed, provider="ollama")["success"] is False
        assert admit_transport(engine.runtime, endpoint, payload, provider="llama_cpp")["success"] is False
        observed.append((endpoint, payload))
        return original(endpoint, payload, callback, **kwargs)

    monkeypatch.setattr(engine.runtime, "request_stream", guarded_request)
    report = run_task_cases(engine, suite(1), model="small:1.5b", timeout_seconds=30, max_calls=1)
    assert report["complete"] is True
    endpoint, payload = observed[0]
    rejected = admit_transport(engine.runtime, endpoint, payload, provider="ollama")
    assert rejected["error_code"] == "execution_scope_missing"


@pytest.mark.parametrize("native", [False, True])
def test_cli_run_selects_configured_native_or_explicit_ollama_on_private_config_copy(tmp_path, monkeypatch, capsys, native):
    import sys
    from tools import qualify_task_model as cli
    original = {"ollama": {"enabled": False}, "server": {"ollama_url": "http://127.0.0.1:9999"},
                "llama_cpp": {"managed_with_ollama": True, "mode": "on"}}
    before = deepcopy(original)
    calls = {}
    balancer = SimpleNamespace(status=lambda *, force: calls.update(vram_refresh=force))

    class Runtime:
        def __init__(self, cfg):
            calls["config"] = cfg

    class Scheduler:
        def __init__(self, runtime, cfg):
            assert cfg is calls["config"]
            assert runtime.vram_balancer is balancer

        def close(self):
            calls["closed"] = True

    def execute(runner, cases, **kwargs):
        cfg = calls["config"]
        assert cfg["ollama"]["enabled"] is (not native)
        assert cfg["llama_cpp"]["managed_with_ollama"] is False
        assert cfg["llama_cpp"]["mode"] == ("on" if native else "off")
        assert cfg["server"]["ollama_url"] == ("http://127.0.0.1:9999" if native else "http://127.0.0.1:12345")
        assert cfg["server"]["request_timeout_seconds"] == 10
        calls["run"] = kwargs
        return {**recorded_run(), "measurement_mode": "simulation"}

    def persist(store, cfg, report, **kwargs):
        calls["persist"] = kwargs
        return {"qualification": {}, "quality_eligible": False}

    monkeypatch.setattr(cli, "load_config", lambda *_: original)
    monkeypatch.setattr(cli, "OllamaRuntime", Runtime)
    monkeypatch.setattr(cli, "AffinityScheduler", Scheduler)
    monkeypatch.setattr(cli, "VRAMBalancer", lambda *_: balancer)
    monkeypatch.setattr(cli, "HardwareBenchmarkRunner", lambda *_, **kw: SimpleNamespace(**kw))
    monkeypatch.setattr(cli, "ArtifactStore", lambda *_: object())
    monkeypatch.setattr(cli, "run_task_cases", execute)
    monkeypatch.setattr(cli, "persist_task_qualification", persist)
    case_path, output_path = tmp_path / "suite.json", tmp_path / "run.json"
    case_path.write_text(json.dumps(suite(2)), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["qualify_task_model", "--run", "--state-dir", str(tmp_path),
        "--cases", str(case_path), "--model", "explicit-model",
        *([] if native else ["--ollama-url", "http://127.0.0.1:12345"]),
        "--timeout-seconds", "10", "--max-calls", "2", "--output", str(output_path)])
    cli.main()
    assert original == before
    assert calls["run"] == {"model": "explicit-model", "timeout_seconds": 10, "max_calls": 2,
                            "calibrate_cold": True, **({"provider": "llama_cpp"} if native else {})}
    assert calls["persist"] == {"reviewed": False, "activate": False}
    assert calls["closed"] is True
    assert calls.get("vram_refresh") is (None if native else True)
    assert json.loads(output_path.read_text())["measurement_mode"] == "simulation"
    assert json.loads(capsys.readouterr().out)["quality_eligible"] is False


@pytest.mark.parametrize("selection,expected", [
    ({}, "llama_cpp"),
    ({"provider": "ollama"}, "ollama"),
    ({"ollama_url": "http://127.0.0.1:12345"}, "ollama"),
    ({"llama_cpp_url": "http://127.0.0.1:12438"}, "llama_cpp"),
])
def test_cli_provider_selection_preserves_native_default_or_explicit_choice(selection, expected):
    from tools.qualify_task_model import _evaluation_provider
    cfg = {"ollama": {"enabled": False}, "server": {"ollama_url": "http://127.0.0.1:11434"},
           "llama_cpp": {"mode": "on", "fallback_to_ollama": True,
                         "models": {"native": {"served_model": "actual-alias", "url": "http://127.0.0.1:12438"}}}}
    args = SimpleNamespace(**{"provider": "auto", "model": "native", "ollama_url": None,
                              "llama_cpp_url": None, **selection})
    assert _evaluation_provider(cfg, args) == expected
    assert cfg["ollama"]["enabled"] is (expected == "ollama")
    assert cfg["llama_cpp"]["fallback_to_ollama"] is False
    if expected == "llama_cpp":
        assert cfg["llama_cpp"]["models"]["native"]["served_model"] == "actual-alias"
    else:
        assert cfg["llama_cpp"]["mode"] == "off"


@pytest.mark.parametrize("changes", [
    {"provider": "llama_cpp", "ollama_url": "http://127.0.0.1:11434"},
    {"provider": "ollama", "llama_cpp_url": "http://127.0.0.1:12438"},
    {"llama_cpp_url": "http://127.0.0.1:12438", "ollama_url": "http://127.0.0.1:11434"},
])
def test_cli_rejects_conflicting_backend_selection(changes):
    from tools.qualify_task_model import _evaluation_provider
    args = SimpleNamespace(**{"provider": "auto", "model": "native", "ollama_url": None,
                              "llama_cpp_url": None, **changes})
    with pytest.raises(ValueError):
        _evaluation_provider({}, args)


def test_magnitude_qualification_requires_owned_identity_and_cold_jobs(tmp_path):
    engine = runner(tmp_path)
    runtime = engine.runtime
    files = [tmp_path / name for name in ("model.gguf", "runtime.exe", "installation.json")]
    for path in files:
        path.write_bytes(b"fixture")
    digest = hashlib.sha256(b"fixture").hexdigest()
    route = SimpleNamespace(model=runtime.model_name, model_path=files[0], executable=files[1],
                            installation=files[2], sha256=digest, context=131072)
    runtime.config["magnitude"] = {"enabled": True, "model": runtime.model_name, "context_tokens": 131072}
    runtime.magnitude = SimpleNamespace(route=route, _check_model_unchanged=lambda: None,
        _candidate={"model_sha256": digest, "executable_sha256": digest, "manifest_sha256": digest},
        verify_candidate=lambda **kw: {"schema": "magnitude-candidate/1", "model": str(files[0]),
            "declared_revision": "a" * 40, "model_sha256": digest, "model_bytes": 7,
            "executable": str(files[1]), "executable_sha256": digest,
            "manifest": str(files[2]), "manifest_sha256": digest, "native_build": "fixture"},
        owned_process_identity=lambda: None,
        inventory=lambda: {"complete": True, "models": [{"name": runtime.model_name, "context_length": 131072,
                           "placement_observed": True, "vram_bytes": 100}]})
    proof = {"model_digest": digest, "provider": "magnitude", "quantization": "GGUF:1",
             "tokenizer_digest": "b" * 64, "template_digest": "c" * 64,
             "runtime_version": "fixture", "device": "cuda:fixture"}
    runtime.execution_identity = lambda *a, **k: proof
    with pytest.raises(ValueError):
        run_task_cases(engine, suite(1), model=runtime.model_name, timeout_seconds=30,
                       max_calls=1, provider="magnitude", calibrate_cold=False)
    report = run_task_cases(engine, suite(1), model=runtime.model_name, timeout_seconds=30,
                            max_calls=1, provider="magnitude")
    assert report["complete"] and report["identity_recheck"] == "matched"
    assert report["inventory"]["provider"] == "magnitude"
    assert report["inventory"]["model_digest"] == digest
    assert report["cases"][0]["measurement"]["vram_required_bytes"] == 100
    assert report["cases"][0]["num_ctx"] == 131072
    assert report["cases"][0]["allocated_context_tokens"] == 131072
    assert report["cases"][0]["requested_context_tokens"] < 131072
    assert report["cases"][0]["transport_dispatches"]["status"] == "observed"
    runtime.execution_identity = lambda *a, **k: None
    failed = run_task_cases(engine, suite(1), model=runtime.model_name, timeout_seconds=30,
                            max_calls=1, provider="magnitude")
    assert not failed["complete"] and not failed["cases"][0]["success"]


def test_cli_magnitude_requires_exact_configured_route():
    from tools.qualify_task_model import _evaluation_provider
    args = SimpleNamespace(provider="magnitude", model="nemo95", ollama_url=None, llama_cpp_url=None)
    config = {"magnitude": {"enabled": True, "model": "nemo95"}}
    assert _evaluation_provider(config, args) == "magnitude"
    args.model = "other"
    with pytest.raises(ValueError):
        _evaluation_provider(config, args)
    args.model, args.ollama_url = "nemo95", "http://127.0.0.1:11434"
    with pytest.raises(ValueError):
        _evaluation_provider(config, args)


def test_repeated_case_cannot_inflate_heldout_denominator(tmp_path):
    cases = suite(2)
    cases["cases"][1]["text"] = cases["cases"][0]["text"]
    with pytest.raises(ValueError, match="repeated prompts"):
        run_task_cases(runner(tmp_path), cases, model="small:1.5b", timeout_seconds=30, max_calls=2)
    report = recorded_run()
    report["cases"][1]["source_hash"] = report["cases"][0]["source_hash"]
    with pytest.raises(ValueError, match="repeated cases"):
        evaluate_task_qualification(report, reviewed=True)


def test_model_cannot_approve_its_own_outputs_or_turn_simulation_into_live_evidence():
    report = recorded_run()
    assert evaluate_task_qualification(report, reviewed=False)["quality_eligible"] is False
    result = evaluate_task_qualification(report, reviewed=True)
    assert result["quality_eligible"] is True
    assert result["qualification"]["max_labels"] == 2
    for row in report["cases"]:
        row["measurement_kind"] = "simulation"
    result = evaluate_task_qualification(report, reviewed=True)
    assert result["quality_eligible"] is False
    assert result["qualification"]["evaluation_kind"] == "simulation"


@pytest.mark.parametrize("dispatch", [None, {"status": "unknown", "count": None},
                                      {"status": "observed", "count": 0},
                                      {"status": "observed", "count": True}])
def test_live_qualification_requires_observed_transport_dispatch(dispatch):
    report = recorded_run()
    report["cases"][0]["transport_dispatches"] = dispatch
    result = evaluate_task_qualification(report, reviewed=True)
    assert result["quality_eligible"] is False
    assert "transport_dispatch_unverified" in result["ineligibility_reasons"]


@pytest.mark.parametrize("mode", ["simulation", None])
def test_run_mode_must_agree_with_live_case_labels(mode):
    report = recorded_run()
    report["measurement_mode"] = mode
    assert all(row["measurement_kind"] == "live" for row in report["cases"])
    result = evaluate_task_qualification(report, reviewed=True)
    assert result["quality_eligible"] is False
    assert result["qualification"]["evaluation_kind"] == "simulation"
    assert "live_measurements_required" in result["ineligibility_reasons"]


def test_wrong_execution_and_critical_fabrication_reject_qualification():
    report = recorded_run()
    report["cases"][0]["execution"] = {**identity(), "template_digest": "wrong"}
    with pytest.raises(ValueError, match="execution identity"):
        evaluate_task_qualification(report, reviewed=True)
    report = recorded_run()
    report["cases"][0]["output"]["path"] = "invented/file.py"
    result = evaluate_task_qualification(report, reviewed=True)
    assert result["quality_eligible"] is False
    assert result["qualification"]["critical_failures"] == 1


def test_persist_preserves_other_routes_and_revalidates_current_manifest(tmp_path):
    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    store = ArtifactStore(tmp_path)
    result = persist_task_qualification(store, cfg, recorded_run(), reviewed=True, activate=True)
    assert result["activated"] is True
    assert result["effective_state"] == "green"
    assert result["host_qualified"] is True
    path = tmp_path / "model-capability-evidence.json"
    before = json.loads(path.read_text())
    assert before["qualifications"][0]["evidence_artifact_id"]
    failed = recorded_run()
    failed["run_id"] = "new-reviewed-failure"
    failed["cases"][0]["output"]["path"] = "invented/file.py"
    result = persist_task_qualification(store, cfg, failed, reviewed=True, activate=True)
    assert result["effective_state"] == "red"
    assert load_execution_manifest(cfg)["available_kinds"] == []
    assert len(json.loads(path.read_text())["qualifications"]) == 1


@pytest.mark.parametrize("reason", [
    "minimum_case_count_not_met", "minimum_group_count_not_met", "run_incomplete",
    "requested_case_count_mismatch", "execution_identity_not_reconfirmed", "transport_dispatch_unverified",
])
def test_persist_insufficient_evidence_keeps_registry_unchanged(tmp_path, reason):
    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    store = ArtifactStore(tmp_path)
    persist_task_qualification(store, cfg, recorded_run(), reviewed=True, activate=True)
    path = tmp_path / "model-capability-evidence.json"
    before = path.read_bytes()
    run = recorded_run(2 if reason == "minimum_case_count_not_met" else 40)
    if reason == "minimum_group_count_not_met":
        for case in run["cases"]:
            case["group"] = "only"
    elif reason == "run_incomplete":
        run["complete"] = False
    elif reason == "requested_case_count_mismatch":
        run["requested_case_count"] += 1
    elif reason == "execution_identity_not_reconfirmed":
        run["identity_recheck"] = "changed"
    elif reason == "transport_dispatch_unverified":
        run["cases"][0].pop("transport_dispatches")
    result = persist_task_qualification(store, cfg, run, reviewed=True, activate=True)
    assert result["ineligibility_reasons"] == [reason]
    assert not result["activated"] and not result["quality_eligible"] and not result["host_qualified"]
    assert result["artifact_id"] and result["qualification"]["evidence_artifact_id"]
    assert path.read_bytes() == before
    profiles = profile_evidence_rows([run], qualifications=[result["qualification"]])
    assert next(row for row in profiles if row["profile"] == "cpu")["observations"][0]["quality_state"] == "insufficient_evidence"


@pytest.mark.parametrize("measurement", [
    {"outcome_unknown": True}, {"in_progress": True}, {"error": "execution_identity_changed"},
    {"error": "verified_model_digest_changed_or_missing"}, {"transport_success": False},
    {"response_received": False}, {},
])
def test_persist_unobservable_dispatch_is_not_a_quality_failure(tmp_path, measurement):
    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    run = recorded_run(2)
    for case in run["cases"]:
        case.update(success=False, output=None, source_shape_valid=False, measurement=measurement)
    result = persist_task_qualification(ArtifactStore(tmp_path), cfg, run, reviewed=True, activate=True)
    assert not result["activated"]
    assert "case_outcome_unverified" in result["ineligibility_reasons"]
    assert "quality_floor_not_met" not in result["ineligibility_reasons"]
    assert result["qualification"]["metrics"]["case_count"] == 0
    assert not (tmp_path / "model-capability-evidence.json").exists()


@pytest.mark.parametrize("failure", ["hallucination", "malformed"])
def test_persist_missing_dispatch_does_not_hide_verified_failure(tmp_path, failure):
    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    store = ArtifactStore(tmp_path)
    persist_task_qualification(store, cfg, recorded_run(), reviewed=True, activate=True)
    run = recorded_run(2)
    run["cases"][0].pop("transport_dispatches")
    case = run["cases"][1]
    if failure == "hallucination":
        case["output"]["path"] = "invented/file.py"
    else:
        case.update(output=None, source_shape_valid=False, measurement={
            "transport_success": True, "response_received": True, "response_valid": False,
        })
    result = persist_task_qualification(store, cfg, run, reviewed=True, activate=True)
    assert "transport_dispatch_unverified" in result["ineligibility_reasons"]
    assert result["qualification"]["metrics"]["case_count"] == 1
    assert result["activated"] and not result["quality_eligible"]
    assert not load_execution_manifest(cfg)["available_kinds"]


@pytest.mark.parametrize("change", [{"identity_recheck": "changed"}, {"measurement_mode": "simulation"}])
def test_persist_unverified_run_vetoes_apparent_quality_failure(tmp_path, change):
    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    run = recorded_run(2)
    run.update(change)
    run["cases"][0]["output"]["path"] = "invented/file.py"
    result = persist_task_qualification(ArtifactStore(tmp_path), cfg, run, reviewed=True, activate=True)
    assert not result["activated"]
    assert not (tmp_path / "model-capability-evidence.json").exists()


def test_persist_short_verified_failure_still_revokes_route(tmp_path):
    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    store = ArtifactStore(tmp_path)
    persist_task_qualification(store, cfg, recorded_run(), reviewed=True, activate=True)
    run = recorded_run(2)
    run["cases"][0]["output"]["path"] = "invented/file.py"
    result = persist_task_qualification(store, cfg, run, reviewed=True, activate=True)
    assert "critical_failures_present" in result["ineligibility_reasons"]
    assert result["activated"] and not result["quality_eligible"]
    assert not load_execution_manifest(cfg)["available_kinds"]
    profiles = profile_evidence_rows([run], qualifications=[result["qualification"]])
    assert next(row for row in profiles if row["profile"] == "cpu")["observations"][0]["quality_state"] == "reviewed_fail"


def test_persist_without_explicit_latency_budget_stays_host_unqualified(tmp_path):
    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    run = recorded_run()
    run["scope"].pop("latency_budget_ms")
    run["host_measurements"][0].pop("latency_budget_ms")
    result = persist_task_qualification(ArtifactStore(tmp_path), cfg, run, reviewed=True, activate=True)
    assert result["activated"] is True
    assert result["quality_eligible"] is True
    assert result["host_qualified"] is False
    assert result["effective_state"] == "amber"


def test_unreviewed_or_legacy_evidence_never_overwrites_current_state(tmp_path):
    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    store = ArtifactStore(tmp_path)
    with pytest.raises(ValueError, match="explicit review"):
        persist_task_qualification(store, cfg, recorded_run(), reviewed=False, activate=True)
    path = tmp_path / "model-capability-evidence.json"
    assert not path.exists()
    path.write_text('{"schema_version":1}')
    with pytest.raises(ValueError, match="schema must be reviewed"):
        persist_task_qualification(store, cfg, recorded_run(), reviewed=True, activate=True)
    assert path.read_text() == '{"schema_version":1}'


class Process:
    def __init__(self, rss=100_000_000, children=()):
        self.rss, self.child_processes = rss, children
        self.started = 123

    def create_time(self):
        return self.started

    def is_running(self):
        return True

    def children(self, recursive=False):
        assert recursive is True
        return list(self.child_processes)

    def memory_info(self):
        return SimpleNamespace(rss=self.rss)


def process_api(owners=(42,), process=None):
    return SimpleNamespace(
        net_connections=lambda **kwargs: [SimpleNamespace(status="LISTEN", pid=pid,
            laddr=SimpleNamespace(ip="127.0.0.1", port=11434)) for pid in owners],
        Process=lambda pid: process or Process(children=(Process(500_000_000),)),
        virtual_memory=lambda: SimpleNamespace(available=2_000_000_000),
    )


def test_memory_sampler_requires_unambiguous_kernel_ownership_and_tracks_process_tree():
    sampler = BackendMemorySampler("http://127.0.0.1:11434", psutil_module=process_api())
    sampler.sample_vram()
    measured = sampler.measured_ram()
    assert measured["peak_ram_bytes"] == 600_000_000
    assert measured["ram_measurement_scope"] == "verified_backend_process_tree_rss"
    assert measured["ram_budget_bytes"] == 2_600_000_000
    ambiguous = BackendMemorySampler("http://127.0.0.1:11434", psutil_module=process_api((42, 43)))
    assert ambiguous.measured_ram()["peak_ram_bytes"] is None
    foreign = BackendMemorySampler("http://other-host:11434", psutil_module=process_api())
    assert foreign.measured_ram()["peak_ram_bytes"] is None


def test_pid_reuse_does_not_create_new_memory_observation():
    backend = Process()
    sampler = BackendMemorySampler("http://127.0.0.1:11434", psutil_module=process_api(process=backend))
    count = sampler.measured_ram()["ram_sample_count"]
    backend.started = 456
    backend.rss = 9_000_000_000
    sampler.sample_vram()
    assert sampler.measured_ram()["ram_sample_count"] == count
    assert sampler.measured_ram()["peak_ram_bytes"] == 100_000_000


def test_initial_cpu_calibration_produces_actual_measured_host_bucket(tmp_path, monkeypatch):
    import local_ai_hub.task_qualification as module
    actual_class = BackendMemorySampler
    monkeypatch.setattr(module, "BackendMemorySampler", lambda url, **kwargs:
                        actual_class(url, psutil_module=process_api()))
    engine = runner(tmp_path)
    engine.runtime._supports_http_attempt_telemetry = True
    report = run_task_cases(engine, suite(20), model="small:1.5b", timeout_seconds=30, max_calls=20)
    assert report["complete"] is True
    assert len(report["host_measurements"]) == 1
    measured = report["host_measurements"][0]
    assert measured["load_state"] == "cold"
    assert measured["sample_count"] == 20
    assert measured["peak_ram_bytes"] == 600_000_000
    assert measured["device_kind"] == "cpu"
    assert measured["hardware_fingerprint"] == report["hardware_fingerprint"]
    assert measured["latency_budget_ms"] == report["scope"]["latency_budget_ms"]
    assert measured["p95_total_ms"] <= measured["latency_budget_ms"]
    assert report["inventory"]["device"] == measured["device"]
    cfg = {**engine.config, "server": {"state_dir": str(tmp_path)}}
    result = persist_task_qualification(ArtifactStore(tmp_path), cfg, report, reviewed=True, activate=True)
    assert result["quality_eligible"] is True
    assert result["host_qualified"] is True
    assert result["effective_state"] == "green"


@pytest.fixture
def native_runner(tmp_path, monkeypatch):
    """Synthetic adapter/transport fixture; native process proof is tested separately."""
    from local_ai_hub import task_qualification as module
    from local_ai_hub.execution_admission import admit_transport
    from local_ai_hub.request_budget import current_execution_budget
    engine = runner(tmp_path)
    engine.runtime.config["_execution_manifest"] = {"schema_version": 2, "tasks": {}}
    actual = {
        "model": "small:1.5b", "model_digest": "a" * 64, "provider": "llama.cpp-cpu",
        "quantization": "GGUF:15", "tokenizer_digest": "b" * 64, "template_digest": "c" * 64,
        "runtime_version": "synthetic-native-build:sha256:" + "e" * 64,
        "device": "cpu:" + platform.machine(), "device_kind": "cpu", "cpu_threads": 1,
        "provider_settings_hash": "f" * 64, "max_context_tokens": 4096,
        "allocated_context_tokens": 8192, "context_slots": 2,
        "size_bytes": 500_000_000, "endpoint_url": "http://127.0.0.1:11434",
        "served_model": "actual-native-alias",
    }
    state = SimpleNamespace(engine=engine, actual=actual, loaded=True, allow_load=True, calls=[],
                            after_request=None, ledgers=[])

    def observe(runtime, name, *, payload=None, deadline=None):
        assert runtime is engine.runtime and name == "small:1.5b"
        if payload is not None:
            assert payload["options"]["num_gpu"] == 0
            assert payload["options"]["num_thread"] == 1
            if payload["options"]["native_backend_settings_hash"] != actual["provider_settings_hash"]:
                return None
        return deepcopy(actual) if state.loaded else None

    def plan(*_, **kwargs):
        state.calls.append("plan")
        return deepcopy(actual) if state.allow_load else None

    def unload(*_, **kwargs):
        state.calls.append("unload")
        state.loaded = False
        return True

    def ensure(*_, **kwargs):
        state.calls.append("load")
        state.loaded = True
        return True

    def request_once(endpoint, payload, callback, **kwargs):
        state.calls.append("generate")
        assert state.loaded is True
        assert kwargs["deadline"] > 0
        assert admit_transport(engine.runtime, endpoint, payload, provider="llama.cpp-cpu") is None
        changed = {**payload, "prompt": payload["prompt"] + " changed"}
        assert admit_transport(engine.runtime, endpoint, changed, provider="llama.cpp-cpu")["success"] is False
        state.ledgers.append(current_execution_budget())
        on_dispatch = kwargs.get("on_dispatch")
        if callable(on_dispatch):
            on_dispatch(1.0)
            on_dispatch(2.0)
        result = FakeRuntime.request_stream(engine.runtime, endpoint, payload, callback)
        if state.after_request:
            state.after_request()
        return result

    def unexpected(*_, **kwargs):
        raise AssertionError("native qualification must not use Ollama metadata, runtime fallback or retry wrappers")

    engine.runtime.llama_cpp = SimpleNamespace(
        _managed_slot=lambda *_: nullcontext(True), unload_model=unload, ensure_model=ensure,
        _model_info=lambda *_args, **_kwargs: {"actual-native-alias": {"status": {
            "value": "loaded" if state.loaded else "unloaded"}}},
        _request_stream_once=request_once,
    )
    monkeypatch.setattr(engine.runtime, "request", unexpected)
    monkeypatch.setattr(engine.runtime, "request_stream", unexpected)
    monkeypatch.setattr(module, "observe_llama_cpp_identity", observe)
    monkeypatch.setattr(module, "verify_llama_cpp_cpu_load_plan", plan)
    monkeypatch.setattr(module, "BackendMemorySampler", lambda url, **kwargs:
                        BackendMemorySampler(url, psutil_module=process_api()))
    return state


@pytest.mark.parametrize("cold", [False, True])
def test_native_adapter_uses_one_observed_execution_and_records_actual_allocation(native_runner, cold):
    state = native_runner
    run = run_task_cases(state.engine, suite(20), model="small:1.5b", timeout_seconds=30,
                         max_calls=20, provider="llama_cpp", calibrate_cold=cold)
    assert all(row["success"] for row in run["cases"])
    assert all(row["transport_dispatches"] == {"status": "observed", "count": 2}
               for row in run["cases"])
    assert state.calls == (["plan", "unload", "load", "generate"] if cold else ["generate"]) * 20
    assert all(ledger is state.ledgers[0] for ledger in state.ledgers)
    assert run["execution_budget"]["usage"]["physical_calls"] == 20
    assert run["inventory"]["provider"] == "llama.cpp-cpu"
    assert run["inventory"]["execution_parameters"]["options"]["native_backend_settings_hash"] == "f" * 64
    assert run["host_measurements"][0]["max_context_tokens"] == 8192
    assert run["host_measurements"][0]["load_state"] == ("cold" if cold else "warm")
    assert run["host_measurements"][0]["device_kind"] == "cpu"
    assert all(row["num_ctx"] == 4096 and row["allocated_context_tokens"] == 8192 for row in run["cases"])
    result = evaluate_task_qualification(run, reviewed=True)
    assert result["qualification"]["max_context_tokens"] == 4096
    assert result["qualification"]["execution_parameters"] == run["inventory"]["execution_parameters"]
    assert run["qualified"] is False


def test_native_adapter_requires_already_loaded_proof_before_scheduling(native_runner):
    state = native_runner
    state.loaded = False
    with pytest.raises(ValueError, match="already loaded CPU model"):
        run_task_cases(state.engine, suite(1), model="small:1.5b", timeout_seconds=30,
                       max_calls=1, provider="llama_cpp")
    assert state.engine.scheduler.calls == [] and state.calls == []


def test_native_adapter_does_not_unload_or_generate_without_owned_cold_plan(native_runner):
    state = native_runner
    state.allow_load = False
    run = run_task_cases(state.engine, suite(1), model="small:1.5b", timeout_seconds=30,
                         max_calls=1, provider="llama_cpp")
    assert state.calls == ["plan"]
    assert run["cases"][0]["success"] is False
    assert run["host_measurements"] == []


def test_native_adapter_rejects_changed_settings_after_response(native_runner):
    state = native_runner
    state.after_request = lambda: state.actual.update(provider_settings_hash="changed")
    run = run_task_cases(state.engine, suite(1), model="small:1.5b", timeout_seconds=30,
                         max_calls=1, provider="llama_cpp", calibrate_cold=False)
    assert state.calls == ["generate"]
    assert run["cases"][0]["success"] is False
    assert run["host_measurements"] == []


def test_native_thread_override_must_match_actual_process(native_runner):
    with pytest.raises(ValueError, match="thread count differs"):
        run_task_cases(native_runner.engine, suite(1), model="small:1.5b", timeout_seconds=30,
                       max_calls=1, provider="llama_cpp", cpu_threads=2)
    assert native_runner.calls == []


def test_zero_vram_without_actual_cpu_intent_is_unknown(tmp_path, monkeypatch):
    import local_ai_hub.task_qualification as module
    monkeypatch.setattr(module, "BackendMemorySampler", lambda url, **kwargs:
                        BackendMemorySampler(url, psutil_module=process_api()))
    engine = runner(tmp_path)
    engine.config["_hardware"]["profile"] = "high"
    run = run_task_cases(engine, suite(20), model="small:1.5b", timeout_seconds=30, max_calls=20)
    assert run["host_measurements"] == []
    assert run["inventory"]["device"] == "unmeasured"


def test_host_qualification_requires_observed_placement_and_unique_gpu():
    from local_ai_hub.task_qualification import _host_observations

    inventory = {**model(), "device_kind": "gpu", "device": "unmeasured"}
    scope = {"task_kind": "classify", "purpose": "log_level", "language": "en",
             "output_schema_id": "schema", "prompt_contract_id": "prompt"}
    measurement = {"end_to_end_latency_ms": 10, "peak_ram_bytes": 100, "ram_budget_bytes": 1000,
                   "model_load_event": True, "vram_required_bytes": 200, "gpu_name": "GPU A",
                   "peak_vram_bytes": 300, "vram_budget_bytes": 2000,
                   "peak_vram_scope": "device_wide_sampled_during_inference"}
    row = {"success": True, "measurement": measurement, "allocated_context_tokens": 4096,
           "input_tokens": 100, "output_limit": 128}
    def observe(names):
        return _host_observations([row], dict(inventory), scope=scope, receipt_id="receipt", gpu_names=names)

    assert observe(("GPU A",)) == []  # An estimate alone is not placement evidence.
    measurement.update(observed_device_kind="gpu", vram_required_source="loaded_model_details")
    assert observe(("GPU A", "GPU B")) == []
    assert observe(("GPU B",)) == []
    assert observe(("GPU A",))[0]["device"] == "gpu:GPU A"
    measurement.pop("peak_vram_scope")
    assert observe(("GPU A",)) == []


def test_missing_residency_inventory_cannot_claim_cold_or_warm(tmp_path, monkeypatch):
    import local_ai_hub.task_qualification as module
    monkeypatch.setattr(module, "BackendMemorySampler", lambda url, **kwargs:
                        BackendMemorySampler(url, psutil_module=process_api()))
    engine = runner(tmp_path)
    native_metadata = engine.runtime.native_ollama_metadata
    monkeypatch.setattr(engine.runtime, "native_ollama_metadata", lambda model, endpoint, **kwargs:
                        {"complete": False, "models": []} if endpoint == "/api/ps"
                        else native_metadata(model, endpoint, **kwargs))
    experiment_id = "c" * 64
    report = run_task_cases(engine, suite(20), model="small:1.5b", timeout_seconds=30, max_calls=20,
                            recipe_experiment_id=experiment_id)
    assert report["recipe_experiment_id"] == experiment_id
    assert report["host_measurements"] == []
    assert all(not row["measurement"]["model_load_event"] and not row["measurement"]["model_reuse_event"]
               for row in report["cases"])


def test_all_seven_profiles_remain_visible_without_fabricated_host_coverage():
    raw = recorded_run()
    simulated = deepcopy(raw)
    simulated["profile"] = "max"
    for row in simulated["cases"]:
        row["measurement_kind"] = "simulation"
    rows = profile_evidence_rows([raw, simulated])
    assert len(rows) == 7
    statuses = {row["profile"]: row["evidence_status"] for row in rows}
    assert statuses["cpu"] == "live_observations"
    assert statuses["max"] == "unit_or_simulated_only"
    assert statuses["high"] == "unverified"
    assert all(row["release_qualified"] is False for row in rows)



def test_forcing_profile_name_on_one_host_never_counts_as_another_physical_tier():
    cpu = recorded_run()
    forced_max = deepcopy(cpu)
    forced_max["profile"] = "max"
    rows = {row["profile"]: row for row in profile_evidence_rows([cpu, forced_max])}
    assert rows["cpu"]["actual_hosts"] == ["test-host"]
    assert rows["max"]["actual_host_count"] == 0
    assert rows["max"]["evidence_status"] == "profile_override_or_hardware_unverified"
    assert rows["max"]["observations"][0]["observed_hardware_profile"] == "cpu"


@pytest.mark.parametrize("change", ["model", "execution", "dataset", "output"])
def test_profile_report_rejects_stale_or_mismatched_review(change):
    raw = recorded_run()
    receipt = evaluate_task_qualification(raw, reviewed=True)["qualification"]
    if change == "model":
        receipt["model"] = "different-model"
    elif change == "execution":
        receipt["template_digest"] = "different-template"
    elif change == "dataset":
        raw["cases"][0]["source_hash"] = "changed-source"
    else:
        raw["cases"][0]["output"]["label"] = "WRONG"
    rows = profile_evidence_rows([raw], qualifications=[receipt])
    observation = rows[0]["observations"][0]
    assert observation["quality_state"] == "receipt_mismatch"
    assert observation["quality_metrics"] is None


def test_profile_report_keeps_quality_review_and_sample_denominators_explicit():
    raw = recorded_run()
    qualification = evaluate_task_qualification(raw, reviewed=True)["qualification"]
    rows = profile_evidence_rows([raw], qualifications=[qualification])
    observed = rows[0]["observations"][0]
    assert observed["quality_state"] == "reviewed_pass"
    assert observed["observed_case_count"] == 40
    assert observed["quality_metrics"]["case_count"] == 40
    assert observed["latency_sample_count"] == 0
    assert observed["p95_total_ms"] is None
    assert rows[0]["release_qualified"] is False
