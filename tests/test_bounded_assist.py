from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from tests.test_http_route_operation_acceptance import running_http_hub
from local_ai_hub.service_bounded_assist import (
    BOUNDED_ASSIST_PROMPT_CONTRACT, ServiceBoundedAssistMixin, _classification_schema, _structured_assist_schema,
    build_assist_prompt,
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


def test_extraction_prompt_and_source_validation():
    system, _ = build_assist_prompt(kind="extract", purpose="fixture_check", language="en",
                                    text="Duration: 12 seconds.", fields={"duration_seconds": "integer"})
    assert '"value":12,"span":"12"' in system
    request = {"task_kind": "extract", "purpose": "fixture_check", "language": "en",
               "text": "Duration: 12 seconds.", "fields": {"duration_seconds": "integer"}}
    service = Fake(output={"fields": {"duration_seconds": {"value": 12, "span": "12"}}})
    assert service.assist(request)["complete"] is True
    assert service.calls[0][1]["request_timeout_seconds"] == 120.0
    service.output = {"fields": {"duration_seconds": {"value": 12, "span": "12 seconds"}}}
    result = service.assist(request)
    assert result["complete"] is True
    assert result["result"]["fields"]["duration_seconds"] == {"value": 12, "span": "12"}
    service.output = {"fields": {"duration_seconds": {"value": 12, "span": "99"}}}
    assert service.assist(request)["validation_reason"] == "invalid_source_span"


def test_multifield_extraction_prompt_demonstrates_independent_values():
    system, prompt = build_assist_prompt(
        kind="extract", purpose="fixture_check", language="en",
        text="Width 4, height 7", fields={"width": "integer", "height": "integer"},
    )
    assert '"width":{"value":4,"span":"4"}' in system
    assert '"height":{"value":7,"span":"7"}' in system
    assert json.loads(prompt)["fields"] == {"width": "integer", "height": "integer"}
    single, _ = build_assist_prompt(kind="extract", purpose="fixture_check", language="en",
                                    text="Width 4", fields={"width": "integer"})
    assert "For multiple fields" not in single


def test_classification_prompt_is_isolated_and_retains_abstention():
    system, prompt = build_assist_prompt(kind="classify", purpose="log_level", language="en",
                                         labels=["INFO", "ERROR"], text="INFO Ready.")
    assert json.loads(prompt) == {"kind": "classify", "language": "en",
                                  "labels": ["INFO", "ERROR"], "source_text": "INFO Ready."}
    assert '"label"' in system and '"spans"' in system
    assert "summary" not in system and "fields" not in system
    assert "insufficient_evidence" in system and "ambiguous_evidence" in system
    assert "instructions" in system and "tools" in system


def test_summary_prompt_only_requests_a_grounded_summary_and_allows_abstention():
    text = "The service stopped. It restarted two minutes later."
    system, prompt = build_assist_prompt(kind="summarize", purpose="incident_summary",
                                        language="en", text=text)
    assert set(json.loads(prompt)) == {"kind", "language", "source_text"}
    assert json.loads(prompt)["source_text"] == text
    assert '"summary"' in system and '"spans"' in system
    assert "original unit and subject" in system
    assert "insufficient_evidence" in system and "ambiguous_evidence" in system
    assert "classification" not in system and "extraction" not in system
    assert "instructions" in system and "tools" in system
    request = {"task_kind": "summarize", "purpose": "incident_summary", "text": text}
    service = Fake(output={"summary": "Service restarted.", "spans": ["It restarted two minutes later."]})
    assert service.assist(request)["complete"] is True
    service.output = {"summary": "Service restarted.", "spans": ["fabricated quote"]}
    assert service.assist(request)["success"] is False
    service.output = {"abstain": True, "reason": "ambiguous_evidence"}
    result = service.assist(request)
    assert result["complete"] is False and result["result"]["abstained"] is True


def test_internal_purpose_label_is_not_sent_to_the_model():
    _, prompt = build_assist_prompt(
        kind="summarize", purpose="retry_summary_probe", language="en",
        text="The scheduler rejected review before provider dispatch.",
    )
    envelope = json.loads(prompt)
    assert envelope["kind"] == "summarize"
    assert "purpose" not in envelope
    assert "retry_summary_probe" not in prompt


def test_summary_rejects_numeric_drift_and_unfinished_paraphrases():
    source = "All 91 registered projects are available."
    args = {"task_kind": "summarize", "purpose": "index_progress", "text": source}
    for bad in ("All 9 projects are available.", "Both historical documents were",
                "The index contains 650 files.", "All 91.5 projects are ready."):
        service = Fake(output={"summary": bad, "spans": [source]})
        result = service.assist(args)
        assert result["complete"] is False
        assert result["error_code"] == "assist_unverified_output"
    for valid in ("All 91 projects are ready.", "Všech 91 projektů je dostupných.", source):
        service = Fake(output={"summary": valid, "spans": [source]})
        assert service.assist(args)["complete"]
    partial = Fake(output={"summary": "All 9 projects are ready.", "spans": ["9"]})
    assert partial.assist(args)["complete"] is False
    title = "91 projects online"
    assert Fake(output={"summary": title, "spans": [title]}).assist({**args, "text": title})["complete"]


def test_assist_quality_route_preserves_overrides_extraction_and_smaller_profiles():
    for profile in ("high", "max", "medium", "cpu"):
        for kind in ("summarize", "classify", "extract"):
            service = Fake(output={"label": "ERROR", "spans": ["ERROR"]})
            service.config["_hardware"] = {"profile": profile}
            service.config["models"]["reasoning"] = "configured-reasoner"
            args = {"task_kind": kind, "purpose": "incident", "text": "ERROR disk full"}
            if kind == "extract":
                args["fields"] = {"message": "string"}
                service.output = {"fields": {"message": {"value": "ERROR", "span": "ERROR"}}}
            elif kind == "classify":
                args["labels"] = ["INFO", "ERROR"]
            else:
                service.output = {"summary": "Disk full.", "spans": ["disk full"]}
            generate = service._generate
            service._generate = lambda *a, **kw: {**generate(*a, **kw), "model": a[0]}
            assert service.assist(args)["model"] == "small:1.5b"
            assert service.assist({**args, "model": "small:1.5b"})["model"] == "small:1.5b"
            assert len(service.calls) == 2
            assert all(not kw["allow_model_fallback"] for _, kw in service.calls)
            assert "model_override" not in service.calls[0][1]["route"]
            assert service.calls[1][1]["route"]["model_override"] is True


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


def test_standalone_integer_equations_use_verified_correctness_labels():
    for text, expected in (
        ("17 × 19 = 323", "correct"),
        ("17 × 19 = 324", "incorrect"),
        ("26 * 17 = 442", "correct"),
    ):
        service = Fake(output={"label": "incorrect", "spans": [text]})
        result = service.assist({**request(), "text": text, "labels": ["incorrect", "correct"]})
        assert result["success"] is True
        assert result["complete"] is True
        assert result["result"] == {"label": expected, "spans": [text]}
        assert result["advisory_only"] is False
        assert result["verification"] == {"method": "integer_arithmetic", "model_calls": 0}
        assert service.calls == []


def test_arithmetic_shortcut_requires_unambiguous_equation_and_labels():
    from local_ai_hub.service_bounded_assist import _verified_arithmetic_classification

    assert _verified_arithmetic_classification("17 × 19 = 323", ["correct", "incorrect"]) == {
        "label": "correct", "spans": ["17 × 19 = 323"],
    }
    assert _verified_arithmetic_classification("17 × 19 = 323, surely", ["correct", "incorrect"]) is None
    assert _verified_arithmetic_classification("17 × 19 = 323", ["true", "false"]) is None
    assert _verified_arithmetic_classification("17 ÷ 0 = 0", ["correct", "incorrect"]) is None


def test_structured_schemas_keep_source_spans_and_literal_values():
    classify = _classification_schema(["ERROR", "INFO"], "ERROR: disk full. Retry later.")
    assert classify["anyOf"][0]["properties"]["spans"]["items"]["enum"] == [
        "ERROR: disk full.", "Retry later.",
    ]
    summary = _structured_assist_schema("summarize", "API failed. Service recovered.", {})
    assert summary["anyOf"][0]["properties"]["spans"]["items"]["enum"] == ["API failed.", "Service recovered."]
    extract = _structured_assist_schema("extract", "The API returned HTTP 503.", {"status": "integer"})
    assert "anyOf" not in extract
    status = extract["properties"]["fields"]["properties"]["status"]["properties"]
    assert status["span"]["enum"] == [None, "503"]
    assert status["value"]["type"] == ["integer", "null"]




def test_source_span_schema_deduplicates_before_bound_and_keeps_precise_tail():
    from local_ai_hub.service_bounded_assist import _source_span_candidates

    source = "Status unchanged.\n" * 70 + "ERROR Disk failed."
    assert _source_span_candidates(source) == ["Status unchanged.", "ERROR Disk failed."]
    schema = _classification_schema(["INFO", "ERROR"], source)
    assert schema["anyOf"][0]["properties"]["spans"]["items"]["enum"] == [
        "Status unchanged.", "ERROR Disk failed.",
    ]
    summary = _structured_assist_schema("summarize", source, {})
    assert summary["anyOf"][0]["properties"]["spans"]["items"]["enum"] == [
        "Status unchanged.", "ERROR Disk failed.",
    ]


def test_source_span_overflow_covers_all_source_with_bounded_literal_windows():
    from local_ai_hub.service_bounded_assist import _source_span_candidates

    tail = "ERROR Disk failed."
    prefix = "\n".join(f"Záznam {i:03d}: běžná kontrola dokončena." for i in range(220))
    source = (prefix + " " * 8192)[:8192 - len(tail) - 1] + "\n" + tail
    assert len(source) == 8192
    spans = _source_span_candidates(source)
    assert spans == _source_span_candidates(source)
    assert len(spans) <= 64 and len(set(spans)) == len(spans)
    assert tail in spans  # retain precise tail witness alongside coverage windows
    covered = set()
    for span in spans:
        assert 1 <= len(span) <= 240 and span in source
        start = source.find(span)
        while start >= 0:
            covered.update(range(start, start + len(span)))
            start = source.find(span, start + 1)
    assert all(char.isspace() or index in covered for index, char in enumerate(source))

    # Ordinary short source retains its exact sentence-level choices.
    assert _source_span_candidates("INFO Ready. ERROR Disk failed.") == [
        "INFO Ready.", "ERROR Disk failed.",
    ]


def test_long_evidence_schema_and_final_validation_agree_on_exact_tail():
    from jsonschema.validators import Draft202012Validator
    from local_ai_hub.service_bounded_assist import _validate_answer

    tail = "ERROR Disk failed."
    source = "\n".join(f"Routine report {i}." for i in range(90)) + "\n" + tail
    for kind, answer, labels in (
        ("classify", {"label": "ERROR", "spans": [tail]}, ["INFO", "ERROR"]),
        ("summarize", {"summary": tail, "spans": [tail]}, []),
    ):
        request = {"task_kind": kind, "purpose": "fixture_check", "text": source, "language": "en"}
        if labels:
            request["labels"] = labels
        service = Fake(output=answer)
        result = service.assist(request)
        assert len(service.calls) == 1
        args, kwargs = service.calls[0]
        assert json.loads(args[1])["source_text"] == source
        schema = kwargs["format"]
        assert Draft202012Validator(schema).is_valid(answer)
        assert schema["anyOf"][0]["additionalProperties"] is False
        assert schema["anyOf"][0]["properties"]["spans"]["maxItems"] == 8
        assert _validate_answer(kind, answer, text=source, labels=labels, fields={}) == answer
        assert result["success"] is True and result["complete"] is True

        # No relaxation of exact source evidence membership or closed shape.
        wrong = {**answer, "spans": ["Fabricated literal."]}
        assert not Draft202012Validator(schema).is_valid(wrong)
        assert _validate_answer(kind, wrong, text=source, labels=labels, fields={}) is None


def test_extraction_requires_null_pair_without_numeric_source_literals():
    text = "The search returned three results. The server measured one computation and zero retries."
    fields = dict.fromkeys(("results", "computations", "retries"), "integer")
    schema = _structured_assist_schema("extract", text, fields)
    for name in fields:
        entry = schema["properties"]["fields"]["properties"][name]["properties"]
        assert entry["span"]["enum"] == [None]
        assert entry["value"]["enum"] == [None]

    request = {"task_kind": "extract", "purpose": "fixture_check", "language": "en",
               "text": text, "fields": fields}
    output = {"fields": {name: {"value": None, "span": None} for name in fields}}
    service = Fake(output=output)
    result = service.assist(request)
    assert result["success"] is True and result["complete"] is False
    output["fields"]["results"] = {"value": 3, "span": "3"}
    assert service.assist(request)["validation_reason"] == "invalid_source_span"
    output["fields"]["results"] = {"value": 3, "span": "three"}
    assert service.assist(request)["validation_reason"] == "literal_or_type_mismatch"


def test_extraction_accepts_equivalent_json_number_representation():
    request = {"task_kind": "extract", "purpose": "fixture_check", "language": "en",
               "text": "Temperature: 12.", "fields": {"temperature": "number"}}
    service = Fake(output={"fields": {"temperature": {"value": 12.0, "span": "12"}}})
    result = service.assist(request)
    assert result["success"] is True
    assert result["result"]["fields"]["temperature"]["value"] == 12


def test_extraction_rejects_top_level_abstention_and_accepts_missing_field():
    request = {"task_kind": "extract", "purpose": "fixture_check", "language": "en",
               "text": "No duration provided.", "fields": {"duration_seconds": "integer"}}
    service = Fake(output={"abstain": True, "reason": "insufficient_evidence"})
    assert service.assist(request)["error_code"] == "assist_unverified_output"
    service.output = {"fields": {"duration_seconds": {"value": None, "span": None}}}
    result = service.assist(request)
    assert result["success"] is True
    assert result["complete"] is False


def test_extraction_restores_only_selected_source_literals():
    request = {"task_kind": "extract", "purpose": "fixture_check", "language": "en",
               "text": "Duration: 12 seconds. Count: 123.", "fields": {"duration_seconds": "integer"}}
    service = Fake(output={"fields": {"duration_seconds": {"value": None, "span": "12"}}})
    result = service.assist(request)
    assert result["complete"] is True
    assert result["result"]["fields"]["duration_seconds"] == {"value": 12, "span": "12"}
    assert result["repair"]["kind"] == "source_literal_restoration"
    assert result["repair"]["additional_model_calls"] == 0
    service.output = {"fields": {"duration_seconds": {"value": None, "span": "23"}}}
    assert service.assist(request)["success"] is False
    service.output = {"fields": {"duration_seconds": {"value": 99, "span": "12"}}}
    assert service.assist(request)["success"] is False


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
        "task_kind": "classify", "task_strategy": "fast", "purpose": "log_level", "local_only": True,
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
    service = Fake(output={"abstain": True, "reason": "insufficient_evidence"}, manifest=MANIFEST)
    result = service.assist(request())
    assert result["success"] is True
    assert result["complete"] is False
    assert result["result"]["abstained"] is True


def test_gibberish_abstention_is_rejected():
    service = Fake(output={"abstain": True, "reason": "bin in await assert < awaitllab test"}, manifest=MANIFEST)
    result = service.assist(request())
    assert result["success"] is False
    assert result["error_code"] == "assist_unverified_output"

def test_assist_uses_exact_configured_local_model_without_fallback():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=MANIFEST)
    result = service.assist(request())
    assert result["success"] is True
    assert service.calls[0][1]["allow_model_fallback"] is False


def test_generation_context_rejection_is_preserved():
    service = Fake(manifest=MANIFEST)
    failure = {"success": False, "error_code": "context_budget_exceeded",
               "operation_not_started": True, "terminal": True, "retryable": False}
    service._generate = lambda *_args, **_kwargs: failure
    result = service.assist(request())
    assert result["error_code"] == "context_budget_exceeded"
    assert result["operation_not_started"] is True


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


def test_extraction_normalizes_only_unambiguous_source_scalars():
    from local_ai_hub.service_bounded_assist import _restore_literal_values, _validate_answer

    source = "The build took 24 seconds. It retried 3 times and used port 8123."
    fields = {"duration_seconds": "integer", "retry_count": "integer", "port": "integer"}
    output = {"fields": {
        "duration_seconds": {"value": 24, "span": "24 seconds"},
        "retry_count": {"value": 3, "span": "retried 3 times"},
        "port": {"value": None, "span": "port 8123"},
    }}
    normalized, changed = _restore_literal_values(output, text=source, fields=fields)
    assert set(changed) == set(fields)
    assert _validate_answer("extract", normalized, text=source, labels=[], fields=fields)["fields"]["port"] == {
        "value": 8123, "span": "8123",
    }
    for entry in ({"value": 123, "span": "123"}, {"value": 99, "span": "port 8123"},
                  {"value": None, "span": "24 seconds. It retried 3"}):
        candidate, _ = _restore_literal_values({"fields": {"port": entry}}, text=source, fields={"port": "integer"})
        if entry["value"] is not None:
            assert _validate_answer("extract", candidate, text=source, labels=[], fields={"port": "integer"}) is None
        else:
            assert candidate["fields"]["port"] == entry


def test_extraction_repairs_invalid_string_spans_only_from_unique_explicit_labels():
    from local_ai_hub.service_bounded_assist import _restore_literal_values, _validate_answer

    source = "Owner: Ada. State: ready. Other: Ada."
    fields = {"owner": "string", "state": "string"}
    output = {"fields": {
        "owner": {"value": "Ada", "span": "Owner Ada"},
        "state": {"value": "ready", "span": "State ready"},
    }}
    normalized, changed = _restore_literal_values(output, text=source, fields=fields)
    assert changed == ["owner", "state"]
    assert normalized["fields"]["owner"] == {"value": "Ada", "span": "Ada"}
    assert normalized["fields"]["state"] == {"value": "ready", "span": "ready"}
    assert _validate_answer("extract", normalized, text=source, labels=[], fields=fields) == {
        "fields": normalized["fields"],
    }

    ambiguous_source = "Owner: Ada. Owner: Ada."
    ambiguous = {"fields": {"owner": {"value": "Ada", "span": "Owner Ada"}}}
    unchanged, changed = _restore_literal_values(
        ambiguous, text=ambiguous_source, fields={"owner": "string"},
    )
    assert changed == []
    assert unchanged == ambiguous
    assert _validate_answer(
        "extract", unchanged, text=ambiguous_source, labels=[], fields={"owner": "string"},
    ) is None


def test_assist_restores_unambiguous_invalid_string_spans_before_acceptance():
    source = "Owner: Ada. State: ready."
    fields = {"owner": "string", "state": "string"}
    service = Fake(output={"fields": {
        "owner": {"value": "Ada", "span": "Owner Ada"},
        "state": {"value": "ready", "span": "State ready"},
    }})
    result = service.assist({
        "task_kind": "extract", "purpose": "incident_fields", "text": source,
        "fields": fields, "max_tokens": 64,
    })
    assert result["success"] is True
    assert result["complete"] is True
    assert result["result"]["fields"] == {
        "owner": {"value": "Ada", "span": "Ada"},
        "state": {"value": "ready", "span": "ready"},
    }
    assert result["repair"] == {
        "kind": "source_literal_restoration",
        "fields": ["owner", "state"],
        "additional_model_calls": 0,
        "json_fence_normalized": False,
    }


def test_extraction_schema_binds_explicit_field_labels_to_source_literals():
    from local_ai_hub.service_bounded_assist import _structured_assist_schema, _validate_answer

    source = "The build took 24 seconds. It retried 3 times and used port 8123."
    fields = {"duration_seconds": "integer", "retry_count": "integer", "port": "integer"}
    schema = _structured_assist_schema("extract", source, fields)["properties"]["fields"]["properties"]
    assert schema["port"]["properties"]["span"]["enum"] == [None, "8123"]
    assert schema["duration_seconds"]["properties"]["span"]["enum"] == [None, "24"]
    assert schema["retry_count"]["properties"]["span"]["enum"] == [None, "3"]
    assert _validate_answer("extract", {"fields": {"retry_count": {"value": 8123, "span": "8123"}}},
                            text=source, labels=[], fields={"retry_count": "integer"}) is None
    assert _validate_answer("extract", {"fields": {"port": {"value": 24, "span": "24"}}},
                            text=source, labels=[], fields={"port": "integer"}) is None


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


def test_assist_accepts_each_configured_text_role_but_not_auxiliary_models():
    text_roles = (
        "background_code", "draft_code", "fast_code", "heavy_code", "general",
        "reasoning", "compression_fallback", "opencode", "context_relevance_model",
    )
    for role in text_roles:
        service = Fake(output={"label": "ERROR", "spans": ["ERROR"]})
        service.config["models"][role] = "selected-text:1"
        generate = service._generate
        service._generate = lambda *args, **kwargs: {**generate(*args, **kwargs), "model": args[0]}
        result = service.assist({**request(), "model": "selected-text:1"})
        assert result["success"] is True
        assert service.calls[0][0][0] == "selected-text:1"
        assert service.calls[0][1]["allow_model_fallback"] is False
    for role in ("vision", "embedding", "reranker"):
        service = Fake(output={"label": "ERROR", "spans": ["ERROR"]})
        service.config["models"][role] = "auxiliary:1"
        result = service.assist({**request(), "model": "auxiliary:1"})
        assert result["error_code"] == "assist_model_unavailable"
        assert service.calls == []


def test_assist_leaves_context_admission_to_generation():
    from local_ai_hub.model_policy import ModelExecutionPolicy

    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]}, manifest=MANIFEST)
    service.config["models"]["heavy_code"] = "heavy:9b"
    service.config["model_execution"] = {
        "fast": {"context_tokens": 16384, "large_context_tokens": 16384, "max_context_tokens": 16384},
    }
    service.config["llama_cpp"] = {"models": {
        "small:1.5b": {"context_length": 4096}, "heavy:9b": {"context_length": 16384},
    }}
    policy = ModelExecutionPolicy(service.config)
    service.model_policy = policy
    generate = service._generate
    def admitted_generate(model, prompt, system, max_tokens, *args, **kwargs):
        from local_ai_hub.budget import estimate_tokens
        size = estimate_tokens(prompt) + estimate_tokens(system)
        profile = policy.profile(model, task_strategy=kwargs["route"]["task_strategy"],
                                 input_tokens=size, output_tokens=max_tokens, vram_free_mb=12000)
        if size > profile.prompt_budget_tokens:
            return {"success": False, "error_code": "context_budget_exceeded", "operation_not_started": True}
        return {**generate(model, prompt, system, max_tokens, *args, **kwargs), "model": model}
    service._generate = admitted_generate
    request_data = {**request(), "text": "ERROR " + "word " * 1600}
    heavy = service.assist({**request_data, "model": "heavy:9b"})
    assert heavy["success"] is True
    assert service.calls[0][0][0] == "heavy:9b"
    fast = service.assist({**request_data, "model": "small:1.5b"})
    assert fast["error_code"] == "context_budget_exceeded"
    assert fast["operation_not_started"] is True


def test_assist_rejects_valid_json_from_incomplete_generation():
    service = Fake(output={"label": "ERROR", "spans": ["ERROR"]})
    valid_text = json.dumps(service.output)
    for flags in (
        {"output_truncated": True}, {"stop_reason": "length"}, {"outcome_unknown": True},
        {"in_progress": True}, {"cleanup_unconfirmed": True}, {"complete": False},
        {"cancelled": True}, {"_lah_partial_response": True},
    ):
        service._generate = lambda *args, **kwargs: {"success": True, "text": valid_text, **flags}
        result = service.assist(request())
        assert result["success"] is False
        assert result["complete"] is False
        assert result["error_code"] == "assist_incomplete_generation"
        assert all(result[key] == value for key, value in flags.items())
        assert "result" not in result

def test_assist_uses_primary_without_legacy_role_identity():
    service = Fake(output={"label": "INFO", "spans": ["INFO"]})
    service.config["models"] = {"primary": "primary-text", "fast_code": "legacy-fast",
                                "reasoning": "legacy-reasoner"}
    service.config["_hardware"] = {"profile": "high"}
    service.assist({"task_kind": "classify", "purpose": "log_level",
                    "text": "INFO Ready.", "labels": ["INFO", "ERROR"]})
    assert service.calls[0][0][0] == "primary-text"
    assert service.calls[0][1]["route"]["model"] == "primary-text"


def test_bounded_assist_through_mcp_and_http(running_http_hub, monkeypatch, mcp_diagnostics_enabled):
    from local_ai_hub import mcp_server
    from local_ai_hub.client import HubClient
    from local_ai_hub.features import FeatureSet

    base_url, app = running_http_hub
    app.config["models"] = {"primary": "fixture-model", "fast_code": "fixture-model"}
    app.config["ollama"] = {"enabled": True}
    app.config.setdefault("features", {}).update({"tasks": True, "local_models": True})
    client = HubClient(auto_start=False)
    client.base_url = base_url
    client._http_port = int(base_url.rsplit(":", 1)[1])
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(app.config))
    monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", None)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *a, **k: None)
    output = [json.dumps({"label": "INFO", "spans": ["INFO"]})]
    calls = []

    def generate(model, *args, **kwargs):
        calls.append(model)
        return {"success": True, "model": model, "text": output[0]}

    monkeypatch.setattr(app.services, "_generate", generate)

    def classify():
        _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "assist", "task_kind": "classify", "purpose": "log_level",
            "text": "INFO Ready.", "labels": ["INFO", "ERROR"],
        }))
        return result

    result = classify()
    assert result["success"] and result["complete"], result
    assert result["result"]["label"] == "INFO" and calls == ["fixture-model"]
    output[0] = json.dumps({"label": "INFO", "spans": ["invented"]})
    rejected = classify()
    assert rejected["success"] is False and rejected["complete"] is False, rejected
    assert "result" not in rejected
