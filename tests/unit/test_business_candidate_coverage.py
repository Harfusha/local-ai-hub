import hashlib
import json
import ast
from types import SimpleNamespace

import pytest

from local_ai_hub.source_business_guards import source_business_rule_evidence

from local_ai_hub.http_routes_post import attach_project_business_logic_draft
from local_ai_hub.preprocess_cards import (
    _refresh_project_business_logic_freshness,
    _source_business_logic_candidates,
)


def test_rule_candidates_preserve_identical_guards_at_distinct_lines(tmp_path):
    from local_ai_hub.repo_knowledge_discovery import business_rule_candidate_from_file_card

    source = tmp_path / "orders.py"
    source.write_text("def check(x):\n    assert x > 0\n    x -= 1\n    assert x > 0\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    evidence = source_business_rule_evidence(source, digest, observation_limit=None)
    store = SimpleNamespace(root=tmp_path, manifest=lambda: ({"project_id": "12345678-1234-1234-1234-123456789abc"}, "revision"))
    records = business_rule_candidate_from_file_card(store, source.name, digest, {"evidence": evidence}, "source-ast-guard")
    assert [r["evidence"][0]["start_line"] for r in records] == [2, 4]
    assert len({r["id"] for r in records}) == 2
    assert records == business_rule_candidate_from_file_card(store, source.name, digest, {"evidence": evidence}, "source-ast-guard")
    pages = [
        business_rule_candidate_from_file_card(store, source.name, digest, {"evidence": [item]}, "source-ast-guard")[0]
        for item in evidence
    ]
    assert pages == records
    from local_ai_hub.repo_knowledge import _digest_value
    from local_ai_hub.repo_knowledge_discovery import _BUSINESS_RULE_GENERATOR
    assert records[0]["id"] == "auto-rule-" + _digest_value(
        [_BUSINESS_RULE_GENERATOR, source.name, evidence[0]["quote"], evidence[0]["value"].strip()]
    )[:24]


def test_publication_deduplicates_processes_only_at_same_source_location(tmp_path, monkeypatch):
    from local_ai_hub import repo_knowledge_discovery as discovery
    from local_ai_hub import source_business_guards as guards
    from local_ai_hub import source_business_sequences as sequences

    source = tmp_path / "flow.py"
    source.write_text("# synthetic source", encoding="utf-8")
    quote = "if ready: advance()"

    def card(line):
        return {"evidence": [{"quote": quote, "line_start": line}]}

    monkeypatch.setattr(guards, "source_business_rule_evidence", lambda *_a, **_kw: [])
    monkeypatch.setattr(guards, "source_state_transition_processes", lambda *_a, **_kw: [card(2), card(10)])
    monkeypatch.setattr(sequences, "source_call_sequence_processes", lambda *_a, **_kw: [card(2)])
    try:
        _, transitions, _, _, _ = discovery._source_publication_items(str(source), "fixture")
        assert [item["evidence"][0]["line_start"] for item in transitions] == [10]
    finally:
        discovery._source_publication_items.cache_clear()


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_source_segment_matches_python_for_unicode_and_multiline(newline):
    from local_ai_hub.source_business_guards import _source_segment

    source = newline.join(["def platba(částka):", "    if (částka >", "        10):", "        return 'žádost'", ""])
    for node in ast.walk(ast.parse(source)):
        assert _source_segment(source, node) == ast.get_source_segment(source, node)


def test_python_publication_reaches_rules_beyond_preview_limit(tmp_path, monkeypatch):
    from local_ai_hub import repo_knowledge_discovery as discovery

    source = tmp_path / "orders.py"
    source.write_text("\n".join(
        f"def validate_{i}(amount):\n    if amount < {i}:\n        raise ValueError('invalid')\n"
        for i in range(40)
    ), encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert len(source_business_rule_evidence(source, digest)) == 16
    all_rules = source_business_rule_evidence(source, digest, observation_limit=None)
    assert len(all_rules) == 40
    batches = []
    monkeypatch.setattr(discovery, "auto_publish_authorized", lambda *args: True)
    def publish(config, root, path, source_digest, card, model):
        batches.extend(card["evidence"])
        return "published"
    monkeypatch.setattr(discovery, "publish_business_rule_card_candidate", publish)
    monkeypatch.setattr("local_ai_hub.source_business_sequences.source_call_sequence_processes", lambda *args, **kwargs: [])
    monkeypatch.setattr("local_ai_hub.source_business_guards.source_state_transition_processes", lambda *args, **kwargs: [])
    assert discovery.publish_source_business_candidates({}, str(tmp_path), source.name, digest) == "published"
    assert batches == all_rules


@pytest.mark.parametrize("filename,content", [
    ("policy.md", "\n".join(f"- Order {i} must be approved." for i in range(24))),
    ("schema.sql", "\n".join(f"CREATE TABLE orders_{i} (id int PRIMARY KEY);" for i in range(24))),
    ("schema.json", json.dumps({"$schema": "https://json-schema.org/draft/2020-12/schema",
                                "properties": {f"amount{i}": {"minimum": i} for i in range(24)}}, indent=2)),
    ("orders.feature", "\n".join(f"Scenario: order {i}\n  Given an order\n  Then it is approved\n" for i in range(24))),
])
def test_non_python_publication_reaches_rules_beyond_preview(tmp_path, monkeypatch, filename, content):
    from local_ai_hub import repo_knowledge_discovery as discovery

    source = tmp_path / filename
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    preview = source_business_rule_evidence(source, digest, strict=True)
    complete = source_business_rule_evidence(source, digest, strict=True, observation_limit=None)
    assert len(preview) == 16
    assert len(complete) == 24
    published = []
    monkeypatch.setattr(discovery, "auto_publish_authorized", lambda *args: True)
    def publish(config, root, path, source_digest, card, model):
        published.extend(card["evidence"])
        return "published"
    monkeypatch.setattr(discovery, "publish_business_rule_card_candidate", publish)
    monkeypatch.setattr("local_ai_hub.source_business_sequences.source_call_sequence_processes", lambda *args, **kwargs: [])
    assert discovery.publish_source_business_candidates({}, str(tmp_path), filename, digest) == "published"
    assert published == complete


@pytest.mark.parametrize("suffix,language,argument", [
    (".js", "javascript", "x"), (".ts", "typescript", "x: number"),
])
def test_parsed_publication_traverses_beyond_preview(tmp_path, monkeypatch, suffix, language, argument):
    from local_ai_hub import repo_knowledge_discovery as discovery
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available(language):
        pytest.skip(f"optional {language} parser unavailable")
    source = tmp_path / ("rules" + suffix)
    source.write_text("\n".join(
        f"function rule{i}({argument}) {{ if (x < {i}) {{ throw new Error('invalid'); }} return x; }}"
        for i in range(24)
    ), encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    preview = source_business_rule_evidence(source, digest, strict=True)
    complete = source_business_rule_evidence(source, digest, strict=True, observation_limit=None)
    assert len(complete) == 24
    assert len(preview) < len(complete)
    published = []
    monkeypatch.setattr(discovery, "auto_publish_authorized", lambda *args: True)
    def publish(config, root, path, source_digest, card, model):
        published.extend(card["evidence"])
        return "published"
    monkeypatch.setattr(discovery, "publish_business_rule_card_candidate", publish)
    monkeypatch.setattr("local_ai_hub.source_business_sequences.source_call_sequence_processes", lambda *args, **kwargs: [])
    assert discovery.publish_source_business_candidates({}, str(tmp_path), source.name, digest) == "published"
    assert published == complete


def test_exhausted_parser_budget_is_reported_as_limited(tmp_path, monkeypatch):
    from local_ai_hub import repo_knowledge_discovery as discovery

    source = tmp_path / "rules.ts"
    source.write_text("function rule(x: number) { return x > 0; }", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    calls = []
    def limited(text, language, **options):
        calls.append(options)
        return {"status": "ok", "business_status": "limited"}
    monkeypatch.setattr("local_ai_hub.treesitter_parser.parse_treesitter_with_status", limited)
    monkeypatch.setattr(discovery, "auto_publish_authorized", lambda *args: True)
    assert discovery.publish_source_business_candidates({}, str(tmp_path), source.name, digest) == "analysis_limited"
    assert calls == [{"include_business_guards": True, "full_business": True}]


@pytest.mark.parametrize("suffix", [".py", ".ts"])
def test_process_publication_reaches_sequences_beyond_preview(tmp_path, monkeypatch, suffix):
    from local_ai_hub import repo_knowledge_discovery as discovery
    from local_ai_hub.source_business_sequences import source_call_sequence_processes
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if suffix == ".ts" and not is_treesitter_available("typescript"):
        pytest.skip("optional TypeScript parser unavailable")
    source = tmp_path / ("flows" + suffix)
    if suffix == ".py":
        content = "\n".join(f"def flow{i}(order, payment):\n    order.validate{i}()\n    payment.capture{i}()\n"
                            for i in range(24))
    else:
        content = "\n".join(f"function flow{i}(order: O, payment: P) {{ order.validate{i}(); payment.capture{i}(); }}"
                            for i in range(24))
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert len(source_call_sequence_processes(source, digest)) == 16
    complete = source_call_sequence_processes(source, digest, limit=None)
    assert len(complete) == 24
    published = []
    monkeypatch.setattr(discovery, "auto_publish_authorized", lambda *args: True)
    def publish(config, root, path, source_digest, card, model, **kwargs):
        published.append(card)
        return "published"
    monkeypatch.setattr(discovery, "_publish_process_card_candidate", publish)
    assert discovery.publish_source_business_candidates({}, str(tmp_path), source.name, digest) == "published"
    assert published == complete


def test_full_transition_scan_preserves_else_if_context(tmp_path, monkeypatch):
    from local_ai_hub import repo_knowledge_discovery as discovery
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("typescript"):
        pytest.skip("optional TypeScript parser unavailable")
    source = tmp_path / "states.ts"
    source.write_text("\n".join(
        f'function flow{i}(o: Order) {{ if (o.status === "new{i}") {{ o.status = "paid"; }} '
        f'else if (o.status === "paid{i}") {{ o.status = "shipped"; }} '
        f'else {{ o.status = "cancelled"; }} }}' for i in range(12)
    ), encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    published = []
    monkeypatch.setattr(discovery, "auto_publish_authorized", lambda *args: True)
    monkeypatch.setattr(discovery, "publish_business_rule_card_candidate", lambda *args: "published")
    monkeypatch.setattr("local_ai_hub.source_business_sequences.source_call_sequence_processes", lambda *args, **kwargs: [])
    def publish(config, root, path, source_digest, card, model, **kwargs):
        published.append(card)
        return "published"
    monkeypatch.setattr(discovery, "_publish_process_card_candidate", publish)
    assert discovery.publish_source_business_candidates({}, str(tmp_path), source.name, digest) == "published"
    assert len(published) == 36
    conditions = [card["process_flow"]["transitions"][0]["condition"] for card in published]
    assert all("not (" in condition for condition in conditions[1:3])


def test_publication_pages_retry_without_losing_or_duplicating_records(tmp_path, monkeypatch):
    from local_ai_hub import repo_knowledge_discovery as discovery
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore

    root = tmp_path / "repo"
    metadata = root / ".local-ai-hub"
    metadata.mkdir(parents=True)
    (metadata / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    source = root / "rules.py"
    content = "\n".join(f"def rule{i}(x):\n    if x < {i}:\n        raise ValueError()\n" for i in range(36))
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}
    import local_ai_hub.source_business_guards as guards
    extract = guards.source_business_rule_evidence
    extractions = []
    def counted(*args, **kwargs):
        extractions.append(1)
        return extract(*args, **kwargs)
    monkeypatch.setattr(guards, "source_business_rule_evidence", counted)
    first = discovery.publish_source_business_page(config, str(root), source.name, digest)
    assert first["next_offset"] == 16
    assert discovery.publish_source_business_page(config, str(root), source.name, digest)["next_offset"] == 16
    writer = discovery.publish_business_rule_card_candidate
    monkeypatch.setattr(discovery, "publish_business_rule_card_candidate", lambda *a: "unavailable")
    failed = discovery.publish_source_business_page(config, str(root), source.name, digest, offset=16)
    assert failed == {"status": "writer_unavailable", "next_offset": None}
    monkeypatch.setattr(discovery, "publish_business_rule_card_candidate", writer)
    second = discovery.publish_source_business_page(config, str(root), source.name, digest, offset=16)
    assert second["next_offset"] == 32
    assert len(extractions) == 1
    discovery._source_publication_items.cache_clear()  # A restarted worker has no cached extraction.
    source.write_text(content + "\n# changed", encoding="utf-8")
    assert discovery.publish_source_business_page(config, str(root), source.name, digest, offset=32)["status"] == "source_changed"
    source.write_text(content, encoding="utf-8")
    assert discovery.publish_source_business_page(config, str(root), source.name, digest, offset=32)["next_offset"] is None
    records = RepoKnowledgeStore(root).catalog()["records"]
    assert len([item for item in records if item["record"]["kind"] == "business_rule"]) == 36
    assert len(extractions) == 2


def test_generated_claims_do_not_hide_uncited_source_rules_and_processes():
    inventory = {
        "status": "generated_draft",
        "summary": "Order handling",
        "rules": [{"statement": "Existing rule", "evidence_ids": ["r1"]}],
        "processes": [{"title": "Shipping", "statement": "Ship orders", "evidence_ids": ["p1"]}],
        "evidence": [
            {"id": "r1", "kind": "business_rule", "statement": "Existing rule"},
            {"id": "r2", "kind": "business_rule", "statement": "Refund only paid orders"},
            {"id": "p1", "kind": "process", "statement": "Ship orders"},
            {"id": "p2", "kind": "process", "statement": "Approve a refund"},
        ],
    }
    result = _source_business_logic_candidates(inventory)
    assert result["status"] == "generated_draft"
    assert result["rules"][0] == inventory["rules"][0]
    assert result["processes"][0] == inventory["processes"][0]
    assert result["rules"][1] == {
        "statement": "Refund only paid orders", "evidence_ids": ["r2"], "source_candidate": True,
    }
    assert result["processes"][1] == {
        "title": "Approve a refund", "statement": "Approve a refund", "evidence_ids": ["p2"], "source_candidate": True,
    }
    assert len(result["rules"]) == len(result["processes"]) == 2
    assert len(inventory["rules"]) == len(inventory["processes"]) == 1


def test_source_candidates_respect_limits_and_existing_statements():
    inventory = {
        "rules": [{"statement": "Already described", "evidence_ids": ["r1"]}],
        "evidence": [
            {"id": "r2", "kind": "business_rule", "statement": " already described "},
            {"id": "r3", "kind": "business_rule", "statement": "Another rule"},
            {"id": "r4", "kind": "business_rule", "statement": "Third rule"},
        ],
    }
    result = _source_business_logic_candidates(inventory, per_kind_limit=2)
    assert len(result["rules"]) == 2
    assert result["rules"][1]["evidence_ids"] == ["r3"]


def test_freshness_projection_exposes_uncited_source_without_repeating_claims(tmp_path):
    source = tmp_path / "orders.py"
    source.write_text("paid orders may ship\nunpaid orders cannot ship\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    evidence = [
        {"id": "r1", "kind": "business_rule", "statement": "Paid orders may ship",
         "source": {"path": "orders.py", "content_digest": digest, "quote": "paid orders may ship"}},
        {"id": "r2", "kind": "business_rule", "statement": "Unpaid orders cannot ship",
         "source": {"path": "orders.py", "content_digest": digest, "quote": "unpaid orders cannot ship"}},
    ]
    draft = {"epistemic_class": "llm_draft", "status": "generated_draft", "evidence": evidence,
             "rules": [{"statement": "Shipping requires payment", "evidence_ids": ["r1"]}]}
    fresh = _refresh_project_business_logic_freshness(str(tmp_path), draft)
    assert fresh["freshness"] == "matching_sources"
    assert [rule["evidence_ids"] for rule in fresh["rules"]] == [["r1"], ["r2"]]
    assert fresh["rules"][1]["source_candidate"] is True
    again = _refresh_project_business_logic_freshness(str(tmp_path), fresh)
    assert again["rules"] == fresh["rules"]
    preprocessor = SimpleNamespace(project_business_logic_draft=lambda root: {
        "success": True, "status": "available", "business_logic": draft,
    })
    initial = attach_project_business_logic_draft(
        str(tmp_path), "business logic", {"success": True, "query_mode": "business_logic_overview"},
        preprocessor, limit=1,
    )["business_logic_draft"]
    next_page = attach_project_business_logic_draft(
        str(tmp_path), initial["next_query"], {"success": True, "query_mode": "business_logic_overview"},
        preprocessor, limit=1,
    )["business_logic_draft"]
    assert next_page["rules"][0]["source_candidate"] is True
    assert next_page["rules"][0]["evidence_ids"] == ["r2"]
    assert [item["id"] for item in next_page["evidence"]] == ["r2"]
    source.write_text("changed source", encoding="utf-8")
    stale = _refresh_project_business_logic_freshness(str(tmp_path), draft)
    assert stale["freshness"] == "stale_or_unavailable"
    assert stale["rules"] == []


def test_partial_staleness_retains_only_current_source_candidates(tmp_path):
    current = tmp_path / "current.py"
    old = tmp_path / "old.py"
    current.write_text("paid orders may ship\nunpaid orders cannot ship\n", encoding="utf-8")
    old.write_text("changed source", encoding="utf-8")
    digest = hashlib.sha256(current.read_bytes()).hexdigest()
    evidence = [
        {"id": "r1", "kind": "business_rule", "statement": "Paid orders may ship",
         "source": {"path": "current.py", "content_digest": digest, "quote": "paid orders may ship"}},
        {"id": "r2", "kind": "business_rule", "statement": "Unpaid orders cannot ship",
         "source": {"path": "current.py", "content_digest": digest, "quote": "unpaid orders cannot ship"}},
        {"id": "r3", "kind": "business_rule", "statement": "Old rule",
         "source": {"path": "old.py", "content_digest": "0" * 64, "quote": "old source"}},
    ]
    draft = {"epistemic_class": "llm_draft", "status": "generated_draft", "evidence": evidence,
             "rules": [{"statement": "Payment required", "evidence_ids": ["r1"]},
                       {"statement": "Old claim", "evidence_ids": ["r3"]}]}
    result = _refresh_project_business_logic_freshness(str(tmp_path), draft)
    assert result["status"] == "partial_evidence"
    assert result["freshness"] == "stale_or_unavailable"
    assert result["stale_evidence_count"] == 1
    assert [rule["evidence_ids"] for rule in result["rules"]] == [["r1"], ["r2"]]
    assert result["rules"][1]["source_candidate"] is True
    assert [item["id"] for item in result["evidence"]] == ["r1", "r2"]
    draft["rules"] = [{"statement": "Old claim", "evidence_ids": ["r3"]}]
    source_only = _refresh_project_business_logic_freshness(str(tmp_path), draft)
    assert source_only["status"] == "partial_evidence"
    assert source_only["freshness"] == "stale_or_unavailable"
    assert [rule["evidence_ids"] for rule in source_only["rules"]] == [["r1"], ["r2"]]
    assert all(rule["source_candidate"] for rule in source_only["rules"])
