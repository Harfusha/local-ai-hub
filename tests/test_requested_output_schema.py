import pytest

from test_generation_execution_policy import MODEL, ROUTE, SYSTEM, _service


@pytest.mark.parametrize(
    ("text", "success"),
    [('{"chosen":"A"}', True), ('{"chosen":3}', False), ("not JSON", False), ('{"chosen":NaN}', False)],
)
def test_requested_schema_is_checked_on_actual_model_output(tmp_path, text, success):
    service, runtime, _ = _service(tmp_path)
    runtime.behavior = lambda **_kw: {**runtime.completed(), "response": text}
    schema = {"type": "object", "properties": {"chosen": {"type": "string"}},
              "required": ["chosen"], "additionalProperties": False}
    result = service._generate(MODEL, "fixture", SYSTEM, 64, 0.0, source="delegate:worker",
                               priority=5, route=ROUTE, format=schema, use_cache=False, validate_output_schema=True)
    assert result["success"] is success, result
    assert len(runtime.calls) == 1
    if not success:
        assert result["error_code"] == "output_schema_mismatch"
        assert result.get("text") == text, result


@pytest.mark.parametrize("schema", [{"type": "invalid"}, {"$ref": "https://example.invalid/schema"}])
def test_invalid_or_remote_schema_never_dispatches(tmp_path, schema):
    service, runtime, _ = _service(tmp_path)
    result = service._generate(MODEL, "fixture", SYSTEM, 64, 0.0, source="delegate:worker",
                               priority=5, route=ROUTE, format=schema, use_cache=False, validate_output_schema=True)
    assert result["error_code"] == "invalid_output_schema"
    assert result["request_not_sent"] and not runtime.calls


def test_review_enforces_caller_schema_but_keeps_default_review_advisory(tmp_path):
    service, runtime, _ = _service(tmp_path)
    runtime.behavior = lambda **_kw: {**runtime.completed(), "response": '{"answer":3}'}
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}
    result = service.review({"code": "def f(): return 1", "model": MODEL, "json_schema": schema})
    assert result["error_code"] == "output_schema_mismatch", result
    result = service.review({"code": "def f(): return 1", "model": MODEL})
    assert result["success"] is True, result
    assert result["review_status"] == "requires_verification"


def test_json_mode_and_empty_schema_require_valid_json(tmp_path):
    service, runtime, _ = _service(tmp_path)
    runtime.behavior = lambda **_kw: runtime.completed()
    for schema in ("json", {}):
        result = service.delegate({"task": "Return JSON", "model": MODEL, "format": schema})
        assert result["error_code"] == "output_schema_mismatch", result
