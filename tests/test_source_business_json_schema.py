import hashlib
import json

import pytest

from local_ai_hub.source_business_guards import source_business_rule_evidence
from local_ai_hub.source_business_json_schema import json_schema_constraint_evidence
from local_ai_hub.preprocess_cards import _project_business_logic_evidence
from local_ai_hub.preprocess_card_store import path_file_card_key


def write_source(tmp_path, text):
    source = tmp_path / "order.schema.json"
    data = text.encode("utf-8")
    source.write_bytes(data)
    return source, hashlib.sha256(data).hexdigest()


def test_schema_constraints_are_source_bound_and_scoped(tmp_path):
    text = json.dumps({
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "required": ["amount"],
        "properties": {
            "amount": {"minimum": 0, "maximum": 100},
            "state": {"enum": ["new", "paid"]},
        },
        "examples": [{"minimum": -1000}],
    }, indent=2)
    source, digest = write_source(tmp_path, text)
    evidence = source_business_rule_evidence(source, digest, strict=True)
    assert len(evidence) == 4
    assert any("#/properties/amount/minimum = 0" in item["value"] for item in evidence)
    assert all(item["source_kind"] == "json_schema_constraint" for item in evidence)
    lines = text.splitlines()
    for item in evidence:
        assert item["quote"] in "\n".join(lines[item["line_start"] - 1:])
    source.write_text(text + " ", encoding="utf-8")
    assert json_schema_constraint_evidence(source, digest, 16) is None


@pytest.mark.parametrize("text", [
    '{"minimum": 5}',
    '{"$schema":"https://example.com/schema","minimum":5}',
    '{"$schema":"https://json-schema.org/draft/2020-12/schema","examples":[{"minimum":5}]}',
])
def test_non_schema_or_example_values_are_not_rules(tmp_path, text):
    source, digest = write_source(tmp_path, text)
    assert json_schema_constraint_evidence(source, digest, 16) == []


def test_duplicate_keys_and_invalid_json_are_not_accepted(tmp_path):
    source, digest = write_source(tmp_path, '{"$schema":"https://json-schema.org/draft/2020-12/schema","minimum":0,"minimum":1}')
    assert json_schema_constraint_evidence(source, digest, 16) is None
    source, digest = write_source(tmp_path, '{"$schema":')
    assert json_schema_constraint_evidence(source, digest, 16) is None


def test_limit_and_pointer_escaping(tmp_path):
    text = '{"$schema":"https://json-schema.org/draft/2020-12/schema","properties":{"a/b~c":{"minimum":0,"maximum":10}}}'
    source, digest = write_source(tmp_path, text)
    evidence = json_schema_constraint_evidence(source, digest, 1)
    assert len(evidence) == 1, projection
    assert "#/properties/a~1b~0c/minimum" in evidence[0]["value"]


def test_schema_constraints_reach_project_evidence(tmp_path):
    source, digest = write_source(tmp_path, '''{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "properties": {
    "amount": {"minimum": 0}
  }
}''')
    projection = _project_business_logic_evidence(
        str(tmp_path),
        [{"path": source.name, "content_hash": digest,
          "card_key": path_file_card_key(digest, "deterministic", str(tmp_path), source.name),
          "model": "deterministic", "card_json": "{}"}],
        total_files=1,
    )
    evidence = projection["evidence"]
    assert len(evidence) == 1, projection
    assert evidence[0]["source_kind"] == "json_schema_constraint"
    assert evidence[0]["source"]["start_line"] == 4
    assert "minimum = 0" in evidence[0]["statement"]


def test_multiline_crlf_schema_citations_reach_projection(tmp_path):
    source, digest = write_source(tmp_path, (
        '{\r\n  "$schema": "http://json-schema.org/draft-07/schema#",\r\n'
        '  "required": [\r\n    "amount"\r\n  ]\r\n}'
    ))
    projection = _project_business_logic_evidence(
        str(tmp_path),
        [{"path": source.name, "content_hash": digest,
          "card_key": path_file_card_key(digest, "deterministic", str(tmp_path), source.name),
          "model": "deterministic", "card_json": "{}"}],
        total_files=1,
    )
    assert len(projection["evidence"]) == 1
    assert projection["evidence"][0]["source"]["start_line"] == 3
    assert projection["evidence"][0]["source"]["end_line"] == 5


def test_definitions_and_conditional_constraints_keep_their_scope(tmp_path):
    source, digest = write_source(tmp_path, json.dumps({
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$ref": "#/$defs/Order",
        "$defs": {"Order": {
            "properties": {"amount": {"minimum": 0}},
            "if": {"properties": {"state": {"const": "paid"}}},
            "then": {"required": ["receipt"]},
        }},
    }, indent=2))
    values = [item["value"] for item in json_schema_constraint_evidence(source, digest, 16)]
    assert any("#/$defs/Order/properties/amount/minimum" in value for value in values)
    assert any("#/$defs/Order/if/properties/state/const" in value for value in values)
    assert any("#/$defs/Order/then/required" in value for value in values)


def test_invalid_unicode_and_nonfinite_numbers_are_rejected(tmp_path):
    for text in (
        r'{"$schema":"https://json-schema.org/draft/2020-12/schema","const":"\ud800"}',
        '{"$schema":"https://json-schema.org/draft/2020-12/schema","minimum":1e999}',
    ):
        source, digest = write_source(tmp_path, text)
        assert json_schema_constraint_evidence(source, digest, 16) is None


def test_schema_candidate_publication_is_authorized_and_cited(tmp_path):
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_knowledge_discovery import publish_source_guard_candidates

    root = tmp_path / "project"
    manifest = root / ".local-ai-hub" / "project.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    source = root / "order.schema.json"
    source.write_text(json.dumps({
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "properties": {"amount": {"minimum": 0}},
    }, indent=2), encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    denied = {"security": {"allowed_roots": [str(tmp_path / "other")]}}
    allowed = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_guard_candidates(denied, str(root), source.name, digest) == "not_authorized"
    assert publish_source_guard_candidates(allowed, str(root), source.name, digest) == "published"
    records = [item["record"] for item in RepoKnowledgeStore(root).catalog()["records"]]
    rules = [record for record in records if record["kind"] == "business_rule"]
    assert len(rules) == 1
    assert "minimum = 0" in rules[0]["payload"]["statement"]
    assert rules[0]["payload"]["layer"] == "interpretation"


def test_schema_scan_limit_is_visible_and_named_schemas_are_prioritized(tmp_path):
    rows = []
    for name in [*(f"data-{index:03d}.json" for index in range(65)), "z.schema.json"]:
        data = (b'{"$schema":"https://json-schema.org/draft/2020-12/schema","minimum":0}'
                if name.endswith(".schema.json") else b"{}")
        (tmp_path / name).write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        rows.append({"path": name, "content_hash": digest, "model": "deterministic",
                     "card_key": path_file_card_key(digest, "deterministic", str(tmp_path), name),
                     "card_json": "{}"})
    projection = _project_business_logic_evidence(str(tmp_path), rows, total_files=len(rows))
    assert projection["coverage"]["schema_scan_truncated"] is True
    assert projection["coverage"]["truncated"] is True
    assert any(item["source"]["path"] == "z.schema.json" for item in projection["evidence"])
