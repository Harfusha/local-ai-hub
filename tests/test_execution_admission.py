from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

import pytest

from capability_evidence_support import config, evidence
from local_ai_hub.execution_admission import admit_transport, generation_boundary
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


def test_tool_schema_is_part_of_real_input_budget(qualified):
    qualified[2]["tools"] = [{"description": "long definition " * 4000}]
    cfg, _, payload, _, _, runtime = qualified
    route = {"task_type": "code", "advisory_model": payload["model"], "local_only": True}
    with generation_boundary(cfg, "pipeline:worker", route):
        result = admit_transport(runtime, "/api/generate", payload, provider="ollama")
    assert result["error_code"] == "context_budget_exceeded"
    assert result["operation_not_started"] and not result["retryable"]


def test_explicit_evaluation_preserves_lifetime_under_vram_pressure(qualified):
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
    assert observed_payloads[0]["keep_alive"] == "10m"


def test_transport_does_not_depend_on_quality_receipt_or_revocation(qualified):
    cfg, path, payload, record, route, runtime = qualified
    with generation_boundary(cfg, "assist:classify", route):
        assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None
        assert admit_transport(runtime, "/api/generate", payload, provider="llama.cpp-cpu") is None
        updated = deepcopy(record)
        updated["qualifications"][0]["revoked"] = True
        path.write_text(json.dumps(updated))
        assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None

@pytest.mark.parametrize("source", ["delegate:reasoning", "pipeline:worker"])
def test_automatic_and_explicit_transport_keep_context_and_route_checks_without_qualification(qualified, source):
    cfg, _, payload, _, _, runtime = qualified
    automatic_route = {}
    with generation_boundary(cfg, source, automatic_route):
        budget = ExecutionBudget.from_request(cfg, {})
        with execution_budget_scope(budget):
            budget.reserve(payload["model"], 64, 128)
            assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None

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
            assert mismatched_model["error_code"] == "model_route_mismatch"
            assert mismatched_model["operation_not_started"] and not mismatched_model["retryable"]

    with execution_budget_scope(budget), generation_boundary(
        cfg, source, {"recipe_version": "bounded-tool-loop-v1"},
    ):
        assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None

def test_advisory_configured_model_uses_model_match_without_quality_or_budget_gate(qualified):
    cfg, _, payload, _, _, runtime = qualified
    route = {"advisory_model": payload["model"]}
    with generation_boundary(cfg, "pipeline:worker", route):
        assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None
        budget = ExecutionBudget.from_request(cfg, {})
        with execution_budget_scope(budget):
            budget.reserve(payload["model"], 64, 128)
            assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None
            assert admit_transport(runtime, "/api/generate", {**payload, "model": "other:1.5b"}, provider="ollama") is not None
            assert admit_transport(runtime, "/api/chat", payload, provider="ollama") is None
            assert admit_transport(runtime, "/api/generate", {**payload, "tools": [{"name": "untrusted"}]}, provider="ollama") is None
            with generation_boundary(cfg, "pipeline:worker", {**route, "recipe_version": "bounded-tool-loop-v1"}):
                assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None


@pytest.mark.parametrize(
    ("source", "task_type"),
    [("delegate:reasoning", "reasoning"), ("second-opinion", "reasoning")],
)
def test_text_advisories_skip_quality_receipts_but_keep_local_budget_and_context_fences(
    qualified, source, task_type,
):
    cfg, _, payload, _, _, runtime = qualified
    route = {
        "task_type": task_type, "model": payload["model"],
        "advisory_model": payload["model"], "local_only": True,
    }
    budget = ExecutionBudget.from_request(cfg, {})
    with execution_budget_scope(budget):
        budget.reserve(payload["model"], 64, 128)
        with generation_boundary(cfg, source, route):
            assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None
            remote = admit_transport(runtime, "/api/generate", payload, provider="openai-compatible")
            assert remote["error_code"] == "external_dispatch_not_allowed"
            wrong_context = admit_transport(
                runtime, "/api/generate",
                {**payload, "options": {"num_predict": 128, "num_ctx": 64}}, provider="ollama",
            )
            assert wrong_context["error_code"] == "context_budget_exceeded"


def test_speculative_draft_admission_is_local_and_budgeted_without_quality_receipt(qualified):
    cfg, _, payload, _, _, runtime = qualified
    route = {
        "task_type": "code", "purpose": "local_ai_task.speculative_draft",
        "model": payload["model"], "advisory_model": payload["model"], "local_only": True,
    }
    budget = ExecutionBudget.from_request(cfg, {})
    with execution_budget_scope(budget):
        budget.reserve(payload["model"], 64, 128)
        with generation_boundary(cfg, "speculative-draft", route):
            assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None
            remote = admit_transport(runtime, "/api/generate", payload, provider="openai-compatible")
            assert remote["error_code"] == "external_dispatch_not_allowed"
            wrong_model = admit_transport(
                runtime, "/api/generate", {**payload, "model": "other:1.5b"}, provider="ollama",
            )
            assert wrong_model["error_code"] == "model_route_mismatch"
            wrong_context = admit_transport(
                runtime, "/api/generate",
                {**payload, "options": {"num_predict": 128, "num_ctx": 64}}, provider="ollama",
            )
            assert wrong_context["error_code"] == "context_budget_exceeded"


def test_qualification_scope_cannot_bypass_local_only_external_dispatch(qualified):
    from local_ai_hub.execution_admission import qualification_boundary

    cfg, _, payload, _, _, runtime = qualified
    route = {"model": payload["model"], "advisory_model": payload["model"], "local_only": True}
    budget = ExecutionBudget.from_request(cfg, {})
    with execution_budget_scope(budget):
        budget.reserve(payload["model"], 64, 128)
        with generation_boundary(cfg, "assist:classify", route):
            with qualification_boundary(
                cfg, endpoint="/api/generate", payload=payload, provider="openai-compatible",
            ):
                result = admit_transport(runtime, "/api/generate", payload, provider="openai-compatible")
    assert result is not None
    assert result["error_code"] == "external_dispatch_not_allowed"
    assert result["operation_not_started"] is True


def test_bounded_assist_uses_configured_local_advisory_admission_without_quality_receipt(qualified):
    cfg, _, payload, _, _, runtime = qualified
    route = {
        "task_kind": "classify", "purpose": "log_level", "language": "en",
        "model": payload["model"], "advisory_model": payload["model"], "local_only": True,
    }
    budget = ExecutionBudget.from_request(cfg, {})
    with execution_budget_scope(budget):
        budget.reserve(payload["model"], 64, 128)
        with generation_boundary(cfg, "assist:classify", route):
            assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None
            remote = admit_transport(runtime, "/api/generate", payload, provider="openai-compatible")
            assert remote["error_code"] == "external_dispatch_not_allowed"
            wrong_kind = {**route, "task_kind": "extract"}
            with generation_boundary(cfg, "assist:classify", wrong_kind):
                assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None


@pytest.mark.parametrize(
    ("source", "purpose", "prompt_contract"),
    [("complete_code", "complete_code", "qwen-fim-v1"),
     ("scaffold", "scaffold", "code-scaffold-v1")],
)
def test_code_proposal_admission_skips_quality_receipts_but_keeps_local_and_budget_fences(
    qualified, source, purpose, prompt_contract,
):
    cfg, _, payload, _, _, runtime = qualified
    code_route = {
        "task_kind": "code_generation", "purpose": purpose, "language": "en",
        "domain": "code", "prompt_contract": prompt_contract, "recipe_version": "direct-v1",
        "advisory_model": payload["model"], "local_only": True,
    }
    budget = ExecutionBudget.from_request(cfg, {})
    with execution_budget_scope(budget):
        budget.reserve(payload["model"], 64, 128)
        with generation_boundary(cfg, source, code_route):
            assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None
            remote = admit_transport(runtime, "/api/generate", payload, provider="openai-compatible")
            assert remote["error_code"] == "external_dispatch_not_allowed"
            wrong_model = admit_transport(
                runtime, "/api/generate", {**payload, "model": "other:1.5b"}, provider="ollama",
            )
            assert wrong_model["error_code"] == "model_route_mismatch"
            wrong_context = admit_transport(
                runtime, "/api/generate", {**payload, "options": {"num_predict": 128, "num_ctx": 64}},
                provider="ollama",
            )
            assert wrong_context["error_code"] == "context_budget_exceeded"


def test_local_vision_admission_needs_runtime_budget_not_evaluation_receipt(qualified):
    cfg, _, _text_payload, _, _, runtime = qualified
    model = "vision:small"
    route = {
        "modality": "vision", "model": model, "advisory_model": model,
        "local_only": True, "image_count": 1,
    }
    payload = {
        "model": model, "prompt": "Describe the bounded image.", "images": ["ZmFrZQ=="],
        "format": "json", "options": {"num_ctx": 4096, "num_predict": 128},
    }
    budget = ExecutionBudget.from_request(cfg, {})
    with execution_budget_scope(budget):
        budget.reserve(model, 64, 128)
        with generation_boundary(cfg, "vision", route):
            assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None
            remote = admit_transport(runtime, "/api/generate", payload, provider="openai-compatible")
            assert remote["error_code"] == "external_dispatch_not_allowed"
            changed_images = admit_transport(
                runtime, "/api/generate", {**payload, "images": []}, provider="ollama",
            )
            assert changed_images["operation_not_started"] is True
            wrong_context = admit_transport(
                runtime, "/api/generate",
                {**payload, "options": {"num_ctx": 64, "num_predict": 128}}, provider="ollama",
            )
            assert wrong_context["error_code"] == "context_budget_exceeded"

def test_capability_snapshot_separates_configured_actions_from_evaluations():
    from local_ai_hub.execution_admission import capability_snapshot

    manifest = {
        "schema_version": 2, "generation_id": "synthetic", "profile": "medium",
        "available_kinds": [],
        "tasks": {"advisory_text": {"state": "grey", "reason": "no_evaluation", "routes": []}},
    }
    base_config = {"hardware": {"profile": "medium"}, "features": {"tasks": True, "local_models": True},
                   "models": {"general": "configured-fixture-model"}}
    snapshot = capability_snapshot(base_config, manifest)
    assert "advisory_text" in snapshot["available_kinds"]
    assert snapshot["evaluated_kinds"] == []
    assert snapshot["tasks"]["advisory_text"]["configured"] is True
    assert snapshot["provider_readiness"] == "not_checked"
    disabled = capability_snapshot({**base_config, "features": {"tasks": False}}, manifest)
    assert "advisory_text" not in disabled["available_kinds"]


    cpu_manifest = {**manifest, "profile": "cpu"}
    cpu = capability_snapshot({**base_config, "hardware": {"profile": "cpu"}}, cpu_manifest)
    assert "advisory_text" in cpu["available_kinds"]

def test_chat_image_bytes_are_not_counted_as_text_tokens():
    from local_ai_hub.execution_admission import model_input_tokens

    def payload(image):
        return {"messages": [{"role": "user", "content": "Describe the image", "images": [image]}]}

    assert model_input_tokens(payload("a" * 1000000)) == model_input_tokens(payload("abc"))
    assert model_input_tokens(payload("abc")) < 512


def test_chat_image_transport_checks_text_context_without_base64_inflation():
    runtime = SimpleNamespace(config={})
    payload = {"model": "vision", "messages": [{"role": "user", "content": "Describe",
               "images": ["a" * 1000000]}], "options": {"num_ctx": 512, "num_predict": 64}}
    with generation_boundary({}, "vision", {"model": "vision", "model_override": True}):
        assert admit_transport(runtime, "/api/chat", payload, provider="ollama") is None
        oversized = {**payload, "messages": [{"role": "user", "content": "word " * 4000}]}
        assert admit_transport(runtime, "/api/chat", oversized, provider="ollama")["error_code"] == "context_budget_exceeded"
