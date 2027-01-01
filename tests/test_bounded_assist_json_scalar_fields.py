"""Bind exact typed extraction fields in structured JSON inputs."""

import json
from types import SimpleNamespace

from jsonschema.validators import Draft202012Validator
from local_ai_hub.service_bounded_assist import (
    ServiceBoundedAssistMixin, _field_scalar_literals, _structured_assist_schema, _validate_answer,
)


class _Fake(ServiceBoundedAssistMixin):
    def __init__(self, value):
        self.config = {"models": {"fast_code": "fixture-model"}}
        self.runtime = SimpleNamespace(model_digest=lambda *_a, **_kw: "a" * 64)
        self.value = value
        self.calls = []

    def _generate(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return {"success": True, "text": json.dumps(self.value), "model": "fixture-model"}


def test_json_named_numeric_fields_reach_schema_and_actual_assist_validation():
    source = '{"count":12,"remaining":3}'
    fields = {"count": "integer", "remaining": "integer"}
    answer = {"fields": {"count": {"value": 12, "span": "12"},
                         "remaining": {"value": 3, "span": "3"}}}
    request = {"task_kind": "extract", "purpose": "fixture_check", "language": "en",
               "text": source, "fields": fields}
    service = _Fake(answer)
    result = service.assist(request)
    assert len(service.calls) == 1
    args, kwargs = service.calls[0]
    assert json.loads(args[1])["source_text"] == source
    assert kwargs["allow_model_fallback"] is False
    schema = kwargs["format"]
    properties = schema["properties"]["fields"]["properties"]
    assert properties["count"]["properties"]["span"]["enum"] == [None, "12"]
    assert properties["remaining"]["properties"]["span"]["enum"] == [None, "3"]
    assert Draft202012Validator(schema).is_valid(answer)
    assert _validate_answer("extract", answer, text=source, labels=[], fields=fields) == answer
    assert result["success"] is True and result["complete"] is True
    assert result["result"] == answer
    wrong = {"fields": {**answer["fields"], "remaining": {"value": 12, "span": "12"}}}
    assert not Draft202012Validator(schema).is_valid(wrong)
    assert _validate_answer("extract", wrong, text=source, labels=[], fields=fields) is None


def test_exact_json_escaped_key_numeric_lexemes_boolean_and_nested_nonbinding():
    source = r'{"co\u0075nt":12,"remaining":-3,"ratio":1e-2,"ready":true,"other":false,"nested":{"count":99}}'
    fields = {"count": "integer", "remaining": "integer", "ratio": "number", "ready": "boolean"}
    expected = {"count": ("12", 12), "remaining": ("-3", -3), "ratio": ("1e-2", .01), "ready": ("true", True)}
    for name, pair in expected.items():
        assert _field_scalar_literals(source, name, fields[name]) == [pair]
    answer = {"fields": {name: {"span": span, "value": value} for name, (span, value) in expected.items()}}
    schema = _structured_assist_schema("extract", source, fields)
    assert Draft202012Validator(schema).is_valid(answer)
    assert _validate_answer("extract", answer, text=source, labels=[], fields=fields) == answer


def test_json_missing_malformed_duplicate_nested_or_wrong_scalar_is_not_guessed():
    for source in (
        '{"other":12}', '{"outer":{"count":12}}', '{"count":"12","other":3}',
        '{"count":true,"other":12}', '{"count":null,"other":12}',
        '{"count":12,"count":3}', '{"count":12,"nested":{"k":1,"k":2}}',
        '{"count":12,}', '{"count":12} trailing prose', '{"count":NaN,"other":12}',
        '{"count":1e500,"other":12}', '{"count":[12]}',
    ):
        fields = {"count": "integer"}
        assert _field_scalar_literals(source, "count", "integer") == [], source
        schema = _structured_assist_schema("extract", source, fields)
        entry = schema["properties"]["fields"]["properties"]["count"]["properties"]
        assert entry["span"]["enum"] == [None], source
        wrong = {"fields": {"count": {"value": 12, "span": "12"}}}
        assert not Draft202012Validator(schema).is_valid(wrong), source
        assert _validate_answer("extract", wrong, text=source, labels=[], fields=fields) is None, source
        missing = {"fields": {"count": {"value": None, "span": None}}}
        assert Draft202012Validator(schema).is_valid(missing)
        assert _validate_answer("extract", missing, text=source, labels=[], fields=fields) == missing


def test_legacy_prose_binding_and_ambiguity_unchanged():
    for source, name, kind, expected in (
        ("Width 4, height 7", "width", "integer", [("4", 4)]),
        ("Duration: 12 seconds.", "duration_seconds", "integer", [("12", 12)]),
        ("The API returned HTTP 503.", "status", "integer", [("503", 503)]),
        ("12 or 3 were reported", "count", "integer", []),
        ("files: 12; files: 3", "files", "integer", []),
        ("The state is true.", "state", "boolean", [("true", True)]),
    ):
        assert _field_scalar_literals(source, name, kind) == expected
