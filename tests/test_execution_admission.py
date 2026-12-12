from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

import pytest

from capability_evidence_support import config, evidence
from local_ai_hub.execution_admission import admit_generation, admit_transport, generation_boundary
from local_ai_hub.execution_admission import explicit_evaluation_request
from local_ai_hub.model_capability_matrix import execution_settings_identity
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope


@pytest.fixture
def qualified(tmp_path):
    cfg = config()
    cfg["server"] = {"state_dir": str(tmp_path)}
    path = tmp_path / "model-capability-evidence.json"
    cfg["_capability_evidence_path"] = str(path)
    payload = {"model": "small:1.5b", "prompt": "ERROR disk full", "system": "Classify the log.",
               "think": False, "options": {"num_predict": 128, "num_ctx": 4096, "temperature": 0.0}}
    record = evidence()
    for key in ("installed", "qualifications", "host_results"):
        record[key][0]["execution_settings_hash"] = execution_settings_identity(payload)
        record[key][0]["prompt_contract"] = hashlib.sha256(payload["system"].encode()).hexdigest()
    path.write_text(json.dumps(record))
    route = {"task_kind": "classify", "purpose": "log_level", "label_count": 2}
    runtime = SimpleNamespace(model_digest=lambda _: "a" * 64,
                              execution_identity=lambda *_args, **_kwargs: {**record["installed"][0], "device_kind": "cpu"})
    return cfg, path, payload, record, route, runtime


def admit(qualified, *, check_backend=True):
    cfg, _, payload, _, route, runtime = qualified
    return admit_generation(cfg, runtime, model=payload["model"], prompt=payload["prompt"],
                            system=payload["system"], max_tokens=payload["options"]["num_predict"],
                            source="assist:classify", route=route, payload=payload, check_backend=check_backend)


def test_model_input_token_estimate_preserves_json_spacing_contract():
    from local_ai_hub.budget import estimate_tokens
    from local_ai_hub.execution_admission import model_input_tokens

    payload = {
        "messages": [{"role": "user", "content": "a"}],
        "format": {"type": "object"},
        "tools": [{"name": "search"}],
    }
    encoded_messages = json.dumps(payload["messages"], ensure_ascii=False)
    assert encoded_messages == '[{"role": "user", "content": "a"}]'
    expected = estimate_tokens(encoded_messages) + 32
    expected += estimate_tokens(json.dumps(payload["format"], ensure_ascii=False))
    expected += estimate_tokens(json.dumps(payload["tools"], ensure_ascii=False))
    assert model_input_tokens(payload) == expected


def test_qualified_exact_envelope_is_admitted(qualified):
    result = admit(qualified)
    assert result["success"] is True
    assert result["strategy"]["strategy"] == "bounded_specialist"
    assert result["strategy"]["coverage"]["complete"] is False


def test_live_revocation_beats_cached_manifest(qualified):
    cfg, path, _, record, _, _ = qualified
    cfg["_execution_manifest"] = admit(qualified)
    record["qualifications"][0]["revoked"] = True
    path.write_text(json.dumps(record))
    assert admit(qualified)["error_code"] == "model_task_not_qualified"


def test_model_tag_digest_alone_cannot_prove_backend_placement_or_template(qualified):
    del qualified[-1].execution_identity
    assert admit(qualified)["error_code"] == "model_task_not_qualified"


@pytest.mark.parametrize("field,value", [("temperature", 0.9), ("num_ctx", 32768), ("num_ctx", 128), ("num_predict", 512)])
def test_actual_settings_context_and_output_must_match_measured_envelope(qualified, field, value):
    qualified[2]["options"][field] = value
    assert admit(qualified)["error_code"] == "model_task_not_qualified"


def test_backend_artifact_or_template_change_cannot_reuse_old_evidence(qualified):
    runtime = qualified[-1]
    runtime.model_digest = lambda _: "f" * 64
    assert admit(qualified)["success"] is False
    runtime.model_digest = lambda _: "a" * 64
    runtime.execution_identity = lambda *_, **__: {**qualified[3]["installed"][0], "template_digest": "f" * 64}
    assert admit(qualified)["success"] is False


def test_tool_schema_is_part_of_real_input_budget(qualified):
    qualified[2]["tools"] = [{"description": "long definition " * 4000}]
    # Tool schemas are identity-bearing too. Even a matching receipt must not
    # authorize input that exceeds the observed context and input bounds.
    _, path, payload, record, _, _ = qualified
    for key in ("installed", "qualifications", "host_results"):
        record[key][0]["execution_settings_hash"] = execution_settings_identity(payload)
    path.write_text(json.dumps(record))
    assert admit(qualified)["success"] is False


def test_measured_total_must_fit_remaining_request_budget(qualified):
    budget = ExecutionBudget.from_request(qualified[0], {"execution_budget": {"timeout_seconds": 0.2}})
    with execution_budget_scope(budget):
        assert admit(qualified)["success"] is False


def test_explicit_evaluation_forwards_cached_vram_pressure_to_runtime(qualified):
    config = qualified[0]
    budget = ExecutionBudget.from_request(config, {})
    observed_payloads = []

    def request_stream(_endpoint, payload, _on_delta, **_kwargs):
        observed_payloads.append(payload)
        return {"done": True, "prompt_eval_count": 1, "eval_count": 1}

    runtime = SimpleNamespace(
        config={},
        model_policy=ModelExecutionPolicy(config),
        request_stream=request_stream,
    )
    payload = {
        "model": "qwen3.5:9b",
        "prompt": "Reply OK",
        "keep_alive": "10m",
        "options": {"num_predict": 8, "temperature": 0.0},
    }

    with execution_budget_scope(budget):
        result = explicit_evaluation_request(runtime, payload, vram_free_mb=1024)

    assert result["done"] is True
    assert observed_payloads[0]["keep_alive"] == "0s"


def test_transport_rechecks_provider_and_revocation_on_every_attempt(qualified):
    cfg, path, payload, record, route, runtime = qualified
    with generation_boundary(cfg, "assist:classify", route):
        assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None
        wrong = admit_transport(runtime, "/api/generate", payload, provider="llama.cpp-cpu")
        assert wrong["operation_not_started"] is True
        updated = deepcopy(record)
        updated["qualifications"][0]["revoked"] = True
        path.write_text(json.dumps(updated))
        assert admit_transport(runtime, "/api/generate", payload, provider="ollama")["success"] is False

@pytest.mark.parametrize("source", ["delegate:reasoning", "pipeline:worker"])
def test_automatic_transport_requires_qualification_but_explicit_model_override_is_bounded(qualified, source):
    cfg, _, payload, _, _, runtime = qualified
    automatic_route = {}
    with generation_boundary(cfg, source, automatic_route):
        budget = ExecutionBudget.from_request(cfg, {})
        with execution_budget_scope(budget):
            budget.reserve(payload["model"], 64, 128)
            rejected = admit_transport(runtime, "/api/generate", payload, provider="ollama")
            assert rejected is not None
            assert rejected["error_code"] == "model_task_not_qualified"
            assert rejected["operation_not_started"] and not rejected["retryable"]

    explicit_route = {**automatic_route, "model_override": True, "model": payload["model"]}
    with generation_boundary(cfg, source, explicit_route):
        budget = ExecutionBudget.from_request(cfg, {})
        with execution_budget_scope(budget):
            budget.reserve(payload["model"], 64, 128)
            assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None
            oversized_tools = admit_transport(
                runtime, "/api/generate",
                {**payload, "tools": [{"description": "tool schema " * 4000}]}, provider="ollama",
            )
            assert oversized_tools is not None
            assert oversized_tools["operation_not_started"] and not oversized_tools["retryable"]
            insufficient_context = admit_transport(
                runtime, "/api/generate",
                {**payload, "options": {"num_predict": 128, "num_ctx": 64}}, provider="ollama",
            )
            assert insufficient_context is not None
            assert insufficient_context["error_code"] == "context_budget_exceeded"
            mismatched_model = admit_transport(
                runtime, "/api/generate", {**payload, "model": "other:1.5b"}, provider="ollama",
            )
            assert mismatched_model is not None
            assert mismatched_model["operation_not_started"] and not mismatched_model["retryable"]

    with execution_budget_scope(budget), generation_boundary(
        cfg, source, {"recipe_version": "bounded-tool-loop-v1"},
    ):
        assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is not None

def test_advisory_configured_model_keeps_transport_boundaries(qualified):
    cfg, _, payload, _, _, runtime = qualified
    route = {"advisory_model": payload["model"]}
    with generation_boundary(cfg, "pipeline:worker", route):
        assert admit_transport(runtime, "/api/generate", payload, provider="ollama")["error_code"] == "invalid_execution_budget"
        budget = ExecutionBudget.from_request(cfg, {})
        with execution_budget_scope(budget):
            budget.reserve(payload["model"], 64, 128)
            assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None
            assert admit_transport(runtime, "/api/generate", {**payload, "model": "other:1.5b"}, provider="ollama") is not None
            assert admit_transport(runtime, "/api/chat", payload, provider="ollama") is not None
            assert admit_transport(runtime, "/api/generate", {**payload, "tools": [{"name": "untrusted"}]}, provider="ollama") is not None
            with generation_boundary(cfg, "pipeline:worker", {**route, "recipe_version": "bounded-tool-loop-v1"}):
                assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is not None
