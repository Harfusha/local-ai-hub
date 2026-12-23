import hashlib
import json

import pytest

from local_ai_hub.source_business_guards import _BusinessParserUnavailable, source_business_rule_evidence


def test_document_requirements_are_source_bound_and_exclude_examples(tmp_path):
    source = tmp_path / "policy.md"
    source.write_bytes(
        "# Rules\n\n"
        "- Orders must be paid before shipping.\n"
        "- Zákazník nesmí překročit limit.\n\n"
        "```text\nThe system must do anything.\n```\n"
        "> The example must be ignored.\n"
        "<!-- Hidden rules must be ignored. -->\n"
        "    Code must be ignored.\n".encode("utf-8")
    )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    rules = source_business_rule_evidence(source, digest, strict=True)
    assert len(rules) == 2
    assert all(item["source_kind"] == "document_requirement" for item in rules)
    assert all(item["quote"] in source.read_text(encoding="utf-8") for item in rules)
    assert [item["line_start"] for item in rules] == [3, 4]
    with pytest.raises(_BusinessParserUnavailable):
        source_business_rule_evidence(source, "0" * 64, strict=True)


def test_wrapped_document_requirement_preserves_exact_lines(tmp_path):
    source = tmp_path / "rules.markdown"
    source.write_bytes(b"An order must be paid\r\nbefore it can ship.\r\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    rule, = source_business_rule_evidence(source, digest, strict=True)
    assert rule["quote"] == "An order must be paid\r\nbefore it can ship."
    assert "An order must be paid before it can ship." in rule["value"]


def test_adjacent_requirements_keep_independent_source_lines(tmp_path):
    source = tmp_path / "policy.md"
    source.write_bytes("Refunds must be approved.\r\nObjednávky musí být zaplaceny.\r\n".encode("utf-8"))
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    rules = source_business_rule_evidence(source, digest, strict=True)
    assert [(rule["line_start"], rule["quote"]) for rule in rules] == [
        (1, "Refunds must be approved."), (2, "Objednávky musí být zaplaceny."),
    ]


def test_document_requirement_publishes_to_authorized_project(tmp_path):
    from local_ai_hub.repo_knowledge import query_repository_knowledge
    from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates

    root = tmp_path / "project"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    source = b"# Shipping\n\n- Orders must be paid before shipping.\n"
    (root / "shipping.md").write_bytes(source)
    config = {"security": {"allowed_roots": [str(root)]}}
    digest = hashlib.sha256(source).hexdigest()
    assert publish_source_business_candidates(config, str(root), "shipping.md", digest) == "published"
    answer = query_repository_knowledge(config, {"root": str(root), "query": "business logic"})["grounded_answer"]
    assert any("Orders must be paid" in item["statement"] and item["sources"][0]["path"] == "shipping.md"
               for item in answer["statements"])
