from local_ai_hub.service_bounded_assist import _field_scalar_literals, _validate_answer


def test_extract_rejects_another_fields_literal():
    text = "The batch contains 12 files and 3 folders."
    fields = {"files": "integer", "folders": "integer"}
    wrong = {"fields": {
        "files": {"value": 12, "span": "12"},
        "folders": {"value": 12, "span": "12"},
    }}
    right = {"fields": {
        "files": {"value": 12, "span": "12"},
        "folders": {"value": 3, "span": "3"},
    }}
    assert _validate_answer("extract", wrong, text=text, labels=[], fields=fields) is None
    assert _validate_answer("extract", right, text=text, labels=[], fields=fields) == right


def test_count_suffix_and_ambiguous_values():
    assert _field_scalar_literals("12 files and 3 folders", "file_count", "integer") == [("12", 12)]
    assert _field_scalar_literals("12 or 3 were reported", "count", "integer") == []
    assert _field_scalar_literals("The count is 12.", "count", "integer") == [("12", 12)]


def test_multiple_explicit_values_remain_ambiguous():
    assert _field_scalar_literals("files: 12; files: 3", "files", "integer") == []
