from __future__ import annotations

import json
from types import SimpleNamespace
from local_ai_hub.service_bounded_assist import (
    BOUNDED_ASSIST_PROMPT_CONTRACT, ServiceBoundedAssistMixin, _structured_assist_schema,
)


class Fake(ServiceBoundedAssistMixin):
    def __init__(self, *, output=None, manifest=None):
        self.config = {"_assist_manifest": manifest or {}, "models": {"fast_code": "small:1.5b"}}
        self.calls = []
        self.output = output
        self.runtime = SimpleNamespace(model_digest=lambda _model, **_kwargs: "a" * 64)

    def _generate(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return {"success": True, "text": json.dumps(self.output), "model": "small:1.5b"}


from capability_evidence_support import config, model, receipt, perf
from local_ai_hub.model_capability_matrix import resolve_bounded_assist_manifest

_assist_receipt = {**receipt(), "output_schema_id": "bounded_assist.classify.v1",
                    "prompt_contract_id": "bounded_assist.prompt.v1", "valid_until": "2099-01-01T00:00:00Z"}
_assist_perf = {**perf(), "backend_ready": True, "task_kind": "classify", "purpose": "log_level",
                "language": "en", "output_schema_id": "bounded_assist.classify.v1",
                "prompt_contract_id": "bounded_assist.prompt.v1", "qualification_receipt_id": "reviewed-case-set",
                "valid_until": "2099-01-01T00:00:00Z",
                "host_fingerprint": __import__("local_ai_hub.model_capability_matrix", fromlist=["host_fingerprint"]).host_fingerprint(config()["_hardware"])}
MANIFEST = resolve_bounded_assist_manifest(config(), installed=[model()],
                                   qualifications=[_assist_receipt], host_results=[_assist_perf])
ROUTE = {
    "model": "small:1.5b", "model_digest": "a" * 64, "receipt_id": "reviewed",
    "prompt_contract_id": "bounded_assist.prompt.v1",
    "output_schema_id": "bounded_assist.classify.v1",
    "provider": "ollama", "quantization": "Q4_K_M",
    "purpose": "log_level", "language": "en", "limits": {
        "max_input_tokens": 4000, "max_output_tokens": 256, "max_context_tokens": 4096,
        "max_labels": 4,
    }
}


def request():
    return {"task_kind": "classify", "purpose": "log_level", "language": "en",
            "text": "ERROR disk full", "labels": ["ERROR", "INFO"], "max_tokens": 128}


def test_structured_schemas_keep_source_spans_and_literal_values():
    summary = _structured_assist_schema("summarize", "API failed. Service recovered.", {})
    assert summary["anyOf"][0]["properties"]["spans"]["items"]["enum"] == ["API failed.", "Service recovered."]
    extract = _structured_assist_schema("extract", "The API returned HTTP 503.", {"status": "integer"})
    status = extract["anyOf"][0]["properties"]["fields"]["properties"]["status"]["properties"]
    assert status["span"]["enum"] == [None, "503"]
    assert status["value"]["type"] == ["integer", "null"]


def test_assist_accepts_explicit_configured_reasoning_model():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]})
    service.config["models"]["reasoning"] = "reasoner:9b"
    generate = service._generate
    def generate_selected(*args, **kwargs):
        return {**generate(*args, **kwargs), "model": args[0]}
    service._generate = generate_selected
    result = service.assist({**request(), "model": "reasoner:9b"})
    assert result["success"] is True
    assert service.calls[0][0][0] == "reasoner:9b"


def test_assist_executes_one_bounded_local_inference_without_receipt_gate():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=MANIFEST)
    result = service.assist(request())
    assert result["success"] is True
    assert result["complete"] is True
    assert result["model"] == "small:1.5b"
    assert result["advisory_only"] is True
    assert "task_product" not in result
    assert len(service.calls) == 1
    schema = service.calls[0][1]["format"]
    assert schema["anyOf"][0]["properties"]["label"]["enum"] == ["ERROR", "INFO"]
    assert schema["anyOf"][1]["properties"]["abstain"]["const"] is True
    assert service.calls[0][1]["internal"] is True
    assert service.calls[0][1]["route"] == {
        "model": "small:1.5b", "advisory_model": "small:1.5b",
        "task_kind": "classify", "purpose": "log_level", "local_only": True,
        "language": "en", "modality": "text", "domain": "general",
        "prompt_contract": BOUNDED_ASSIST_PROMPT_CONTRACT, "label_count": 2, "field_count": 0,
    }


def test_missing_evaluation_manifest_does_not_hide_assist():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]})
    result = service.assist(request())
    assert result["success"] is True
    assert len(service.calls) == 1


def test_assist_does_not_refresh_model_digest_as_an_execution_gate():
    for digest in ("b" * 64, None):
        service = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=MANIFEST)
        service.runtime.model_digest = lambda _model, **_kwargs: digest
        result = service.assist(request())
        assert result["success"] is True
        assert len(service.calls) == 1


def test_assist_does_not_force_refresh_installed_identity():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=MANIFEST)
    calls = []
    service.runtime.model_digest = lambda model, **kwargs: calls.append((model, kwargs)) or "a" * 64
    assert service.assist(request())["success"] is True
    assert calls == []


def test_purpose_is_a_label_not_a_qualification_key():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=MANIFEST)
    result = service.assist({**request(), "purpose": "architecture_review"})
    assert result["success"] is True
    assert len(service.calls) == 1


def test_invalid_labels_and_extra_fields_fail_before_generation():
    service = Fake(manifest=MANIFEST)
    assert service.assist({**request(), "labels": ["ERROR", "ERROR"]})["error_code"] == "invalid_assist_labels"
    assert service.assist({**request(), "commands": "rm -rf /"})["error_code"] == "invalid_assist_fields"
    assert service.calls == []


def test_model_cannot_claim_evidence_span_not_in_input():
    service = Fake(output={"label": "ERROR", "spans": ["UNSUPPORTED"]}, manifest=MANIFEST)
    result = service.assist(request())
    assert result["error_code"] == "assist_unverified_output"
    assert not result["success"]


def test_abstention_is_not_a_completed_task():
    service = Fake(output={"abstain": True, "reason": "Not enough evidence"}, manifest=MANIFEST)
    result = service.assist(request())
    assert result["success"] is True
    assert result["complete"] is False
    assert result["result"]["abstained"] is True

def test_assist_uses_exact_configured_local_model_without_fallback():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=MANIFEST)
    result = service.assist(request())
    assert result["success"] is True
    assert service.calls[0][1]["allow_model_fallback"] is False


def test_execution_policy_rejection_prevents_inference():
    from types import SimpleNamespace
    service = Fake(manifest=MANIFEST)
    service.model_policy = SimpleNamespace(
        profile=lambda *_args, **_kwargs: SimpleNamespace(prompt_budget_tokens=0)
    )
    result = service.assist(request())
    assert result["error_code"] == "assist_context_unavailable"
    assert service.calls == []

def test_assist_cache_scope_uses_model_and_fixed_prompt_contract():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=MANIFEST)
    a = service.assist(request())
    assert a["success"] is True
    args = service.calls[0][1]
    assert len(args["project_config_digest"]) == 64
    assert args["project_config_digest"] == args["semantic_context_fingerprint"]

    service2 = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest={})
    assert service2.assist(request())["success"] is True
    assert service2.calls[0][1]["project_config_digest"] == args["project_config_digest"]


def test_assist_cache_scope_changes_with_requested_purpose():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]})
    service.assist(request())
    service.assist({**request(), "purpose": "incident_label"})
    assert service.calls[0][1]["project_config_digest"] != service.calls[1][1]["project_config_digest"]


def test_partial_extraction_keeps_valid_literal_fields_and_rejects_the_original_result():
    import copy
    manifest = copy.deepcopy(MANIFEST)
    route = manifest["tasks"]["classify"]["routes"][0]
    route.update(task_kind="extract", purpose="account_fields")
    route["limits"]["max_fields"] = 8
    manifest["tasks"]["extract"] = {"state": "green", "routes": [route]}
    service = Fake(manifest=manifest, output={"fields": {
        "name": {"value": "Ada", "span": "Ada"},
        "count": {"value": 999, "span": "2"},
    }})
    result = service.assist({"task_kind": "extract", "purpose": "account_fields", "text": "Ada has 2 accounts",
                             "fields": {"name": "string", "count": "integer"}, "max_tokens": 128})
    assert not result["success"] and not result["complete"]
    assert not result["operation_not_started"]
    assert result["result"]["fields"] == {"name": {"value": "Ada", "span": "Ada"}}
    assert result["coverage"]["unresolved"] == ["count"]
    assert result["repair"]["additional_model_calls"] == 0
    assert len(service.calls) == 1


def test_format_normalization_is_lossless_and_ambiguous_json_is_rejected():
    import pytest
    from local_ai_hub.service_bounded_assist import _parse_model_json
    value, normalized = _parse_model_json('```json\n{"label":"ERROR","spans":["ERROR"]}\n```')
    assert value == {"label": "ERROR", "spans": ["ERROR"]} and normalized
    for malformed in ('{"label":"ERROR","label":"INFO"}', '{"value":NaN}', 'prefix {"label":"ERROR"}'):
        with pytest.raises(ValueError):
            _parse_model_json(malformed)
def test_repository_search_uses_wildcard_language_and_exact_prompt_contract():
    from local_ai_hub.model_capability_matrix import (
        ASSIST_PROMPT_CONTRACT_ID, REPOSITORY_SEARCH_PURPOSE,
    )

    route = {
        **ROUTE, "purpose": REPOSITORY_SEARCH_PURPOSE, "language": "*",
        "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
        "output_schema_id": "bounded_assist.summarize.v1",
        "limits": {"max_input_tokens": 4000, "max_output_tokens": 256, "max_context_tokens": 4096},
    }
    manifest = {"tasks": {"summarize": {"state": "green", "routes": [route]}}}
    service = Fake(output={"summary": "The search found a stable parser.", "spans": ["def parse(value):"]}, manifest=manifest)
    result = service.assist({
        "task_kind": "summarize", "purpose": REPOSITORY_SEARCH_PURPOSE,
        "language": "*", "text": "Source src/parser.py:1-3\ndef parse(value):", "max_tokens": 128,
    })

    assert result["success"] is True
    assert service.calls[0][0][0] == "small:1.5b"

    wrong_prompt = {"tasks": {"summarize": {"state": "green", "routes": [{
        **route, "prompt_contract_id": "other-prompt.v1",
    }]}}}
    independent = Fake(output={"summary": "A short summary.", "spans": ["text"]}, manifest=wrong_prompt)
    assert independent.assist({
        "task_kind": "summarize", "purpose": REPOSITORY_SEARCH_PURPOSE,
        "language": "*", "text": "text", "max_tokens": 128,
    })["success"] is True
    assert len(independent.calls) == 1
