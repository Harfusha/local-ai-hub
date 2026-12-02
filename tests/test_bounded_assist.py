from __future__ import annotations

import json
from types import SimpleNamespace
from local_ai_hub.service_bounded_assist import ServiceBoundedAssistMixin


class Fake(ServiceBoundedAssistMixin):
    def __init__(self, *, output=None, manifest=None):
        self.config = {"_assist_manifest": manifest or {}}
        self.calls = []
        self.output = output
        self.runtime = SimpleNamespace(model_digest=lambda _model, **_kwargs: "a" * 64)

    def _generate(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return {"success": True, "text": json.dumps(self.output), "model": "small:1.5b"}


ROUTE = {
    "model": "small:1.5b", "model_digest": "a" * 64, "receipt_id": "reviewed",
    "prompt_contract_id": "bounded_assist.prompt.v1",
    "provider": "ollama", "quantization": "Q4_K_M",
    "purpose": "log_level", "language": "en", "limits": {
        "max_input_tokens": 4000, "max_output_tokens": 256, "max_context_tokens": 4096,
        "max_labels": 4,
    }
}
MANIFEST = {"tasks": {"classify": {"state": "green", "routes": [ROUTE]}}}


def request():
    return {"task_kind": "classify", "purpose": "log_level", "language": "en",
            "text": "ERROR disk full", "labels": ["ERROR", "INFO"], "max_tokens": 128}


def test_qualified_assist_requires_digest_pinned_generation_before_cache_or_inference():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=MANIFEST)
    identity_reads = []
    service.runtime.model_digest = lambda *args, **kwargs: identity_reads.append((args, kwargs)) or "a" * 64

    result = service.assist(request())

    assert result["error_code"] == "backend_digest_pin_unavailable"
    assert result["operation_not_started"] is True
    assert "model_digest" not in result
    assert service.calls == []
    assert identity_reads == []


def test_qualified_assist_does_not_execute_on_mutable_tag_backend():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=MANIFEST)
    result = service.assist(request())
    assert result["error_code"] == "backend_digest_pin_unavailable"
    assert result["operation_not_started"] is True
    assert "model_digest" not in result
    assert service.calls == []


def test_unqualified_assist_never_calls_model():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]})
    result = service.assist(request())
    assert result["error_code"] == "assist_not_qualified"
    assert service.calls == []


def test_mutable_tag_digest_snapshot_never_authorizes_assist():
    for digest in ("b" * 64, None):
        service = Fake(manifest=MANIFEST)
        service.runtime.model_digest = lambda _model, **_kwargs: digest
        result = service.assist(request())
        assert result["error_code"] == "backend_digest_pin_unavailable"
        assert "model_digest" not in result
        assert service.calls == []


def test_assist_requests_fresh_installed_identity():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=MANIFEST)
    calls = []
    service.runtime.model_digest = lambda model, **kwargs: calls.append((model, kwargs)) or "a" * 64
    result = service.assist(request())
    assert result["error_code"] == "backend_digest_pin_unavailable"
    assert calls == []
    assert service.calls == []


def test_unsupported_purpose_cannot_relabel_architecture_review():
    service = Fake(manifest=MANIFEST)
    result = service.assist({**request(), "purpose": "architecture_review"})
    assert result["error_code"] == "assist_not_qualified"
    assert service.calls == []


def test_invalid_labels_and_extra_fields_fail_before_generation():
    service = Fake(manifest=MANIFEST)
    assert service.assist({**request(), "labels": ["ERROR", "ERROR"]})["error_code"] == "invalid_assist_labels"
    assert service.assist({**request(), "commands": "rm -rf /"})["error_code"] == "invalid_assist_fields"
    assert service.calls == []


def test_model_cannot_claim_evidence_span_not_in_input():
    from local_ai_hub.service_bounded_assist import _validate_answer

    assert _validate_answer(
        "classify", {"label": "ERROR", "spans": ["UNSUPPORTED"]},
        text="ERROR disk full", labels=["ERROR", "INFO"], fields={},
    ) is None


def test_abstention_is_not_a_completed_task():
    from local_ai_hub.service_bounded_assist import _validate_answer

    result = _validate_answer(
        "classify", {"abstain": True, "reason": "Not enough evidence"},
        text="ERROR disk full", labels=["ERROR", "INFO"], fields={},
    )
    assert result == {"abstained": True, "reason": "Not enough evidence"}

def test_qualified_assist_never_uses_unqualified_fallback_without_digest_pin():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=MANIFEST)
    result = service.assist(request())
    assert result["error_code"] == "backend_digest_pin_unavailable"
    assert service.calls == []


def test_digest_pin_gate_precedes_execution_policy_and_inference():
    from types import SimpleNamespace
    service = Fake(manifest=MANIFEST)
    policy_calls = []
    service.model_policy = SimpleNamespace(
        profile=lambda *_args, **_kwargs: policy_calls.append(True) or SimpleNamespace(prompt_budget=0)
    )
    result = service.assist(request())
    assert result["error_code"] == "backend_digest_pin_unavailable"
    assert policy_calls == []
    assert service.calls == []

def test_no_assist_cache_or_inference_runs_without_digest_pin():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=MANIFEST)
    result = service.assist(request())
    assert result["error_code"] == "backend_digest_pin_unavailable"
    assert "model_digest" not in result
    assert service.calls == []


def test_host_and_output_qualification_do_not_authorize_unpinned_inference():
    import copy
    first = copy.deepcopy(MANIFEST)
    first["tasks"]["classify"]["routes"][0].update(host_fingerprint="host-a", output_schema_id="schema-a")
    second = copy.deepcopy(first)
    second["tasks"]["classify"]["routes"][0].update(host_fingerprint="host-b", output_schema_id="schema-b")
    services = [Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=m) for m in (first, second)]
    for service in services:
        assert service.assist(request())["error_code"] == "backend_digest_pin_unavailable"
        assert service.calls == []

def test_invalid_qualification_fails_closed_before_inference():
    import copy
    broken = copy.deepcopy(MANIFEST)
    del broken["tasks"]["classify"]["routes"][0]["provider"]
    service = Fake(manifest=broken)
    result = service.assist(request())
    assert result["error_code"] == "assist_invalid_qualification"
    assert service.calls == []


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

    assert result["error_code"] == "backend_digest_pin_unavailable"
    assert service.calls == []

    wrong_prompt = {"tasks": {"summarize": {"state": "green", "routes": [{
        **route, "prompt_contract_id": "other-prompt.v1",
    }]}}}
    rejected = Fake(output={"summary": "Not qualified.", "spans": ["text"]}, manifest=wrong_prompt)
    assert rejected.assist({
        "task_kind": "summarize", "purpose": REPOSITORY_SEARCH_PURPOSE,
        "language": "*", "text": "text", "max_tokens": 128,
    })["error_code"] == "assist_not_qualified"
    assert rejected.calls == []
