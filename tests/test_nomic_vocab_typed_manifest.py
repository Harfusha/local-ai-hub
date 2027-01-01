import pytest

from tests.test_nomic_vocab_preflight import fixture_roster
from tools import nomic_vocab_preflight as preflight


def test_typed_manifest_control(monkeypatch):
    role, manifest = fixture_roster(monkeypatch)
    assert len(preflight.role_plan(role, manifest)) == 80


@pytest.mark.parametrize("field,value", [
    ("add_special", 1),
    ("with_pieces", 0),
    ("native_measured_token_count", False),
    ("context_limit_tokens", 512.0),
    ("wire_utf8_bytes", "float"),
    ("row", None),
    ("id_sha256", 17),
    ("missing_row_field", None),
])
def test_manifest_rejects_noncanonical_types(monkeypatch, field, value):
    role, manifest = fixture_roster(monkeypatch)
    if field in {"add_special", "with_pieces"}:
        manifest["flags"][field] = value
    elif field in {"native_measured_token_count", "context_limit_tokens"}:
        manifest[field] = value
    elif field == "missing_row_field":
        del manifest["rows"][0]["role"]
    else:
        manifest["rows"][0][field] = (float(manifest["rows"][0][field]) if value == "float" else value)
    with pytest.raises(ValueError):
        preflight.role_plan(role, manifest)


@pytest.mark.parametrize("case", ["numeric_id", "missing_id", "nonstring_role", "missing_text"])
def test_role_rejects_malformed_fields_with_value_error(monkeypatch, case):
    role, manifest = fixture_roster(monkeypatch)
    item = role["documents"][0]
    if case == "numeric_id":
        item["document_id"] = 1
    elif case == "missing_id":
        del item["document_id"]
    elif case == "nonstring_role":
        item["language"] = []
    else:
        del item["text"]
    # Bind the synthetic malformed input so validation reaches the field checks.
    digest = preflight.digest(preflight.canonical(role))
    monkeypatch.setattr(preflight, "ROLE_CANONICAL", digest)
    manifest["role_only_projection_canonical_sha256"] = digest
    with pytest.raises(ValueError):
        preflight.role_plan(role, manifest)
