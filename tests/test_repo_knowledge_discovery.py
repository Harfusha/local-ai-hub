from __future__ import annotations

import hashlib
import json
import os

import pytest

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_discovery import publish_file_card_candidate


def test_test_code_is_not_published_as_a_business_rule_or_process(tmp_path):
    from local_ai_hub.repo_knowledge_discovery import (
        _is_test_code_path, publish_source_business_candidates,
        publish_source_guard_candidates, publish_source_transition_process_candidate,
    )

    for path in ("tests/test_orders.py", "src/test/java/OrderTest.java",
                 "orders/order_test.go", "ui/order.spec.ts", "ui/__tests__/order.ts"):
        assert _is_test_code_path(path)
    for path in ("orders/order.py", "docs/tests/orders.md", "tests/orders.feature"):
        assert not _is_test_code_path(path)

    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }))
    source = root / "tests/test_orders.py"
    source.parent.mkdir()
    source.write_text("def test_order():\n    assert order.paid\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"security": {"allowed_roots": [str(tmp_path)]}}
    for publish in (publish_source_business_candidates, publish_source_guard_candidates,
                    publish_source_transition_process_candidate):
        assert publish(config, str(root), "tests/test_orders.py", digest) == "no_candidate"
    assert not RepoKnowledgeStore(root).catalog()["records"]


def test_scenario_expectation_can_publish_only_with_current_source_and_authorization(tmp_path):
    from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates

    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }))
    source = root / "shipping.feature"
    source.write_bytes(b"Feature: Shipping\n  Scenario: Paid order\n    Then a label is issued\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"security": {"allowed_roots": [str(tmp_path)]}}
    assert publish_source_business_candidates(config, str(root), source.name, "0" * 64) == "source_changed"
    assert publish_source_business_candidates(config, str(root), source.name, digest) == "published"
    records = RepoKnowledgeStore(root).catalog()["records"]
    assert len(records) == 1
    assert records[0]["freshness"] == "matching_sources"
    assert "execution unverified" in records[0]["record"]["payload"]["statement"]


def _add_large_unrelated_catalog(root):
    folder = root / ".local-ai-hub/knowledge/rules"
    folder.mkdir(parents=True)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    for index in range(129):
        record_id = f"existing-{index:03d}"
        record = {
            "schema_version": 1, "project_id": project_id, "kind": "business_rule", "id": record_id,
            "payload": {"title": record_id, "statement": "A reviewed project rule.", "layer": "intended"},
            "provenance": {"origin_kind": "manual"}, "evidence": [], "relations": [],
        }
        (folder / f"{record_id}.json").write_text(json.dumps(record), encoding="utf-8")


def test_candidate_uses_repository_authorization_is_source_bound_and_preserves_human_edit(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }))
    path = root / "order.py"
    path.write_bytes(b"paid = True\n")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    card = {"evidence": [{"field": "side_effects", "value": "Paid order flag", "quote": "paid = True"}]}
    denied = {"security": {"allowed_roots": []}}
    assert publish_file_card_candidate(denied, str(root), "order.py", digest, card, "model") == "not_authorized"
    config = {"security": {"allowed_roots": [str(tmp_path)]}}
    assert publish_file_card_candidate(config, str(root), "order.py", digest, card, "model") == "published"
    store = RepoKnowledgeStore(root)
    item = store.catalog()["records"][0]
    assert item["record"]["payload"]["layer"] == "interpretation"
    assert item["freshness"] == "matching_sources"
    assert "claim_value" not in item["record"]["payload"]
    record_path = root / ".local-ai-hub" / "knowledge" / "observations" / f"{item['record']['id']}.json"
    record_bytes, manifest_bytes = record_path.read_bytes(), (root / ".local-ai-hub/project.json").read_bytes()
    assert [publish_file_card_candidate(config, str(root), "order.py", digest, card, "model")
            for _ in range(20)] == ["unchanged"] * 20
    assert record_path.read_bytes() == record_bytes
    assert (root / ".local-ai-hub/project.json").read_bytes() == manifest_bytes
    edited = item["record"]
    edited["payload"]["statement"] = "Human correction"
    store.save(edited, expected_revision=item["revision"], owner="operator", idempotency_key="edit",
               authorize_write=lambda: True)
    path.write_bytes(b"paid = False\n")
    new_digest = hashlib.sha256(path.read_bytes()).hexdigest()
    new_card = {"evidence": [{"field": "side_effects", "value": "Paid order flag changed", "quote": "paid = False"}]}
    assert publish_file_card_candidate(config, str(root), "order.py", new_digest, new_card, "model") == "human_preserved"
    assert store.catalog()["records"][0]["record"]["payload"]["statement"] == "Human correction"


def test_file_card_candidate_quote_is_found_after_200_source_lines(tmp_path):
    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }))
    path = root / "order.py"
    path.write_bytes((b"# unrelated source\n" * 205) + b"paid = True\n")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    card = {"evidence": [{"field": "side_effects", "value": "Paid order flag", "quote": "paid = True"}]}
    config = {"security": {"allowed_roots": [str(tmp_path)]}}

    assert publish_file_card_candidate(config, str(root), "order.py", digest, card, "model") == "published"
    evidence = RepoKnowledgeStore(root).catalog()["records"][0]["record"]["evidence"]
    assert evidence == [{
        "schema_version": 1,
        "path": "order.py",
        "content_digest": digest,
        "start_line": 206,
        "end_line": 206,
    }]


def test_file_card_publication_is_not_blocked_by_large_unrelated_catalog(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }))
    _add_large_unrelated_catalog(root)
    source = root / "order.py"
    source.write_bytes(b"paid = True\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    card = {"evidence": [{"field": "side_effects", "value": "Paid order flag", "quote": "paid = True"}]}
    config = {"security": {"allowed_roots": [str(root)]}}

    result = publish_file_card_candidate(config, str(root), "order.py", digest, card, "model")

    assert result == "published"


def test_process_card_publication_is_not_blocked_by_large_unrelated_catalog(tmp_path):
    from local_ai_hub.repo_knowledge_discovery import publish_process_card_candidate

    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }))
    _add_large_unrelated_catalog(root)
    source = root / "order.py"
    source.write_bytes(b"if not order.paid:\n    raise PaymentRequired()\nreturn reschedule(order)\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    flow = {
        "entry": "payment",
        "steps": [
            {"id": "payment", "title": "Check payment", "kind": "decision"},
            {"id": "reschedule", "title": "Reschedule order", "kind": "action"},
            {"id": "reject", "title": "Reject unpaid order", "kind": "terminal"},
        ],
        "transitions": [
            {"from": "payment", "to": "reschedule", "condition": "paid"},
            {"from": "payment", "to": "reject", "condition": "unpaid"},
        ],
    }
    card = {
        "process_flow": flow,
        "evidence": [{"field": "process_flow", "value": "Paid orders may be rescheduled",
                      "quote": "if not order.paid:"}],
    }
    config = {"security": {"allowed_roots": [str(root)]}}

    result = publish_process_card_candidate(config, str(root), "order.py", digest, card, "model")

    assert result == "published"


def test_source_card_without_exact_quote_cannot_publish(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }))
    path = root / "order.py"
    path.write_bytes(b"paid = True\n")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}
    card = {"evidence": [{"field": "purpose", "value": "Paid order", "quote": "missing code"}]}
    assert publish_file_card_candidate(config, str(root), "order.py", digest, card, "model") == "no_candidate"
    assert RepoKnowledgeStore(root).catalog()["records"] == []


def test_file_card_candidate_finds_exact_source_quote_after_line_200(tmp_path):
    from local_ai_hub.repo_knowledge_discovery import candidate_from_file_card

    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }))
    source = root / "orders.py"
    source.write_text("# implementation detail\n" * 205 + "if order.paid:\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    card = {"evidence": [{
        "field": "purpose", "value": "Paid orders enter fulfillment", "quote": "if order.paid:",
    }]}

    record = candidate_from_file_card(RepoKnowledgeStore(root), "orders.py", digest, card, "model")

    assert record is not None
    assert record["evidence"][0]["start_line"] == 206
    assert record["evidence"][0]["end_line"] == 206


def test_process_card_candidate_finds_exact_source_quote_after_line_200(tmp_path):
    from local_ai_hub.repo_knowledge_discovery import process_candidate_from_file_card

    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }))
    source = root / "orders.py"
    source.write_text("# implementation detail\n" * 205 + "if not order.paid:\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    flow = {
        "entry": "payment",
        "steps": [
            {"id": "payment", "title": "Check payment", "kind": "decision"},
            {"id": "fulfill", "title": "Fulfill order", "kind": "action"},
            {"id": "reject", "title": "Reject unpaid order", "kind": "terminal"},
        ],
        "transitions": [
            {"from": "payment", "to": "fulfill", "condition": "paid"},
            {"from": "payment", "to": "reject", "condition": "unpaid"},
        ],
    }
    card = {"process_flow": flow, "evidence": [{
        "field": "process_flow", "value": "Paid orders enter fulfillment", "quote": "if not order.paid:",
    }]}

    record = process_candidate_from_file_card(RepoKnowledgeStore(root), "orders.py", digest, card, "model")

    assert record is not None
    assert record["evidence"][0]["start_line"] == 206
    assert record["evidence"][0]["end_line"] == 206


def test_source_card_with_credential_in_business_claim_cannot_publish(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }))
    path = root / "order.py"
    path.write_bytes(b"paid = True\n")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    card = {"evidence": [{
        "field": "side_effects",
        "value": "Paid orders retry with api_key=ghp_1234567890123456789",
        "quote": "paid = True",
    }]}
    config = {"security": {"allowed_roots": [str(root)]}}

    assert publish_file_card_candidate(config, str(root), "order.py", digest, card, "model") == "no_candidate"
    assert RepoKnowledgeStore(root).catalog()["records"] == []


def test_process_flow_candidate_uses_repository_authorization_and_preserves_human_edit(tmp_path):
    from local_ai_hub.repo_knowledge_discovery import publish_process_card_candidate

    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }))
    source = root / "order.py"
    source.write_bytes(b"if not order.paid:\n    raise PaymentRequired()\nreturn reschedule(order)\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    flow = {
        "entry": "payment",
        "steps": [
            {"id": "payment", "title": "Check payment", "kind": "decision"},
            {"id": "reschedule", "title": "Reschedule order", "kind": "action"},
            {"id": "reject", "title": "Reject unpaid order", "kind": "terminal"},
        ],
        "transitions": [
            {"from": "payment", "to": "reschedule", "condition": "paid"},
            {"from": "payment", "to": "reject", "condition": "unpaid"},
        ],
    }
    card = {
        "process_flow": flow,
        "evidence": [{"field": "process_flow", "value": "Paid orders may be rescheduled",
                      "quote": "if not order.paid:"}],
    }
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_process_card_candidate(
        {"security": {"allowed_roots": []}}, str(root), "order.py", digest, card, "model",
    ) == "not_authorized"
    assert publish_process_card_candidate(
        config, str(root), "order.py", digest,
        {**card, "evidence": [{"field": "process_flow", "value": "Unsupported", "quote": "not in source"}]},
        "model",
    ) == "no_candidate"
    assert publish_process_card_candidate(
        config, str(root), "order.py", digest,
        {**card, "process_flow": {**flow, "entry": "missing"}}, "model",
    ) == "no_candidate"
    assert publish_process_card_candidate(config, str(root), "order.py", digest, card, "model") == "published"

    store = RepoKnowledgeStore(root)
    item = store.catalog()["records"][0]
    assert item["record"]["kind"] == "process"
    assert item["record"]["payload"]["layer"] == "interpretation"
    assert item["record"]["payload"]["flow"] == flow
    assert publish_process_card_candidate(config, str(root), "order.py", digest, card, "model") == "unchanged"
    process_path = root / ".local-ai-hub/knowledge/processes" / f"{item['record']['id']}.json"
    process_bytes = process_path.read_bytes()
    manifest_bytes = (root / ".local-ai-hub/project.json").read_bytes()
    assert [publish_process_card_candidate(config, str(root), "order.py", digest, card, "model")
            for _ in range(20)] == ["unchanged"] * 20
    assert process_path.read_bytes() == process_bytes
    assert (root / ".local-ai-hub/project.json").read_bytes() == manifest_bytes

    edited = item["record"]
    edited["payload"]["statement"] = "Human corrected process interpretation"
    store.save(edited, expected_revision=item["revision"], owner="operator", idempotency_key="edit-process",
               authorize_write=lambda: True)
    source.write_bytes(source.read_bytes() + b"# corrected source\n")
    changed_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert publish_process_card_candidate(config, str(root), "order.py", changed_digest, card, "model") == "human_preserved"
    assert store.get("process", item["record"]["id"])["record"]["payload"]["statement"] == "Human corrected process interpretation"


def test_split_document_rules_replace_only_exact_pristine_generated_drafts(tmp_path):
    from copy import deepcopy
    from local_ai_hub.repo_knowledge import query_declared_knowledge
    from local_ai_hub.repo_knowledge_discovery import (
        publish_business_rule_card_candidate, publish_source_guard_candidates,
    )

    root = tmp_path / "repo"
    knowledge = root / ".local-ai-hub"
    knowledge.mkdir(parents=True)
    (knowledge / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    source = root / "rules.md"
    source.write_bytes(b"Customers must pay.\nOrders must ship.")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}
    old_card = {"evidence": [{"field": "business_rules", "line_start": 1,
                             "quote": "Customers must pay.\nOrders must ship.",
                             "value": "Documented requirement, verify runtime behavior: Customers must pay. Orders must ship."}]}
    assert publish_business_rule_card_candidate(config, str(root), source.name, digest, old_card, "source-ast-guard") == "published"
    store = RepoKnowledgeStore(root)
    old_id = store.catalog()["records"][0]["record"]["id"]
    assert publish_source_guard_candidates(config, str(root), source.name, digest) == "published"
    catalog = store.catalog()
    assert len(catalog["records"]) == 3
    for query in ("business logic records page 0", "business logic", "Customers orders"):
        result = query_declared_knowledge(catalog, query, limit=8)
        assert old_id not in {item["record"]["id"] for item in result["records"]}
    assert store.get("business_rule", old_id)["record"]["id"] == old_id
    partial = deepcopy(catalog)
    partial["records"] = [item for item in partial["records"]
                          if item["record"]["id"] == old_id or item["record"]["evidence"][0]["start_line"] == 1]
    assert old_id in {item["record"]["id"] for item in query_declared_knowledge(
        partial, "business logic records page 0")["records"]}
    reviewed = deepcopy(catalog)
    old = next(item["record"] for item in reviewed["records"] if item["record"]["id"] == old_id)
    old["provenance"]["review_ref"] = "review-1"
    assert old_id in {item["record"]["id"] for item in query_declared_knowledge(
        reviewed, "business logic records page 0")["records"]}
    incomplete = {**catalog, "complete": False}
    assert old_id in {item["record"]["id"] for item in query_declared_knowledge(
        incomplete, "business logic records page 0")["records"]}
    referenced = deepcopy(catalog)
    link = deepcopy(next(item for item in referenced["records"] if item["record"]["id"] == old_id))
    link["record"]["id"] = "manual-rule"
    link["record"]["provenance"] = {"origin_kind": "manual"}
    link["record"]["relations"] = [{"type": "depends_on", "target_kind": "business_rule", "target_id": old_id}]
    referenced["records"].append(link)
    assert old_id in {item["record"]["id"] for item in query_declared_knowledge(
        referenced, "business logic records page 0")["records"]}


def test_business_source_scan_covers_python_rules_after_1mib(tmp_path):
    from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates

    root = tmp_path / "repo"
    knowledge = root / ".local-ai-hub"
    knowledge.mkdir(parents=True)
    (knowledge / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    source = root / "src" / "orders.py"
    source.parent.mkdir()
    data = b"# filler\n" * 120_000 + (
        b"def fulfill(order):\n"
        b"    if not order.paid:\n"
        b"        raise PaymentRequired()\n"
        b"    return order.ship()\n"
    )
    assert 1_048_576 < len(data) < 8_388_608
    source.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}

    outcome = publish_source_business_candidates(config, str(root), "src/orders.py", digest)

    assert outcome == "published"
    rules = [item for item in RepoKnowledgeStore(root).catalog()["records"]
             if item["record"]["kind"] == "business_rule"]
    assert len(rules) == 1
    assert rules[0]["record"]["evidence"][0]["start_line"] > 120_000


@pytest.mark.parametrize("change_source", [False, "append", "same_size_mtime"])
def test_process_batch_extracts_once_and_rechecks_source(tmp_path, monkeypatch, change_source):
    from local_ai_hub import source_business_sequences
    from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates

    root = tmp_path / "repo"
    knowledge = root / ".local-ai-hub"
    knowledge.mkdir(parents=True)
    (knowledge / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    source = root / "orders.py"
    data = (b"def fulfill(order, payment):\n    order.validate()\n    payment.capture()\n\n"
            b"def refund(order, payment):\n    order.cancel()\n    payment.refund()\n")
    source.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    original = source_business_sequences.source_call_sequence_processes
    calls = []

    def extract(path, expected, *, limit):
        assert limit is None
        calls.append((path, expected))
        cards = original(path, expected, limit=limit)
        assert len(cards) == 2
        if change_source == "append":
            path.write_bytes(data + b"# changed\n")
        elif change_source == "same_size_mtime":
            before = path.stat()
            replacement = data.replace(b"validate", b"dispatch")
            assert len(replacement) == len(data) and replacement != data
            path.write_bytes(replacement)
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            assert path.stat().st_size == before.st_size
            assert path.stat().st_mtime_ns == before.st_mtime_ns
        return cards

    monkeypatch.setattr(source_business_sequences, "source_call_sequence_processes", extract)
    outcome = publish_source_business_candidates({"security": {"allowed_roots": [str(root)]}},
                                                str(root), source.name, digest)
    assert calls == [(source, digest)]
    if change_source:
        assert outcome == "source_changed"
        assert not RepoKnowledgeStore(root).catalog()["records"]
    else:
        assert outcome == "published"
        assert len([item for item in RepoKnowledgeStore(root).catalog()["records"]
                    if item["record"]["kind"] == "process"]) == 2


def _publication_fixture(tmp_path, data, name="orders.py"):
    root = tmp_path / "repo"
    knowledge = root / ".local-ai-hub"
    knowledge.mkdir(parents=True)
    (knowledge / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    source = root / name
    source.write_bytes(data)
    return root, source, hashlib.sha256(data).hexdigest(), {"security": {"allowed_roots": [str(root)]}}


_PROCESS_SOURCE = (b"def fulfill(order, payment):\n    order.validate()\n    payment.capture()\n\n"
                   b"def refund(order, payment):\n    order.cancel()\n    payment.refund()\n")


def test_mutated_extraction_cannot_be_reused_after_original_bytes_restored(tmp_path, monkeypatch):
    from local_ai_hub import repo_knowledge_discovery as discovery, source_business_sequences

    root, source, digest, config = _publication_fixture(tmp_path, _PROCESS_SOURCE)
    original = source_business_sequences.source_call_sequence_processes
    calls = []

    def extract(path, expected, *, limit):
        cards = original(path, expected, limit=limit)
        calls.append((path, expected))
        if len(calls) == 1:
            path.write_bytes(_PROCESS_SOURCE + b"# changed\n")
            # Simulate incomplete extraction from the conflicted generation.
            return cards[:1]
        return cards

    monkeypatch.setattr(source_business_sequences, "source_call_sequence_processes", extract)
    assert discovery.publish_source_business_page(config, str(root), source.name, digest) == {
        "status": "source_changed", "next_offset": None}
    assert not RepoKnowledgeStore(root).catalog()["records"]
    # The source generation cache must not preserve a conflicted partial parse.
    source.write_bytes(_PROCESS_SOURCE)
    assert discovery.publish_source_business_candidates(config, str(root), source.name, digest) == "published"
    assert calls == [(source,digest),(source,digest)]
    assert len([row for row in RepoKnowledgeStore(root).catalog()["records"]
                if row["record"]["kind"] == "process"]) == 2


def test_page_digest_recheck_catches_equal_metadata_changed_bytes(tmp_path, monkeypatch):
    from local_ai_hub import repo_knowledge_discovery as discovery, source_business_sequences
    from local_ai_hub.evidence import EvidenceStore

    root, source, digest, config = _publication_fixture(tmp_path, _PROCESS_SOURCE)
    original = source_business_sequences.source_call_sequence_processes
    original_identity = discovery._source_publication_identity
    hash_source = EvidenceStore._hash_source_file
    hashes = []

    def extract(path, expected, *, limit):
        cards = original(path, expected, limit=limit)
        before = path.stat()
        changed = _PROCESS_SOURCE.replace(b"validate",b"dispatch")
        assert len(changed) == len(_PROCESS_SOURCE) and changed != _PROCESS_SOURCE
        path.write_bytes(changed)
        os.utime(path, ns=(before.st_atime_ns,before.st_mtime_ns))
        return cards

    # Model a filesystem whose stat change-time does not expose a content edit.
    monkeypatch.setattr(discovery, "_source_publication_identity", lambda info: (*original_identity(info)[:4],0))
    monkeypatch.setattr(source_business_sequences, "source_call_sequence_processes", extract)
    def counted(path):
        hashes.append(path)
        return hash_source(path)
    monkeypatch.setattr(EvidenceStore, "_hash_source_file", staticmethod(counted))
    assert discovery.publish_source_business_page(config, str(root), source.name, digest) == {
        "status": "source_changed", "next_offset": None}
    assert hashes == [source,source]
    assert not RepoKnowledgeStore(root).catalog()["records"]


def test_ordinary_no_candidate_checks_one_page_boundary_pair(tmp_path, monkeypatch):
    from local_ai_hub import repo_knowledge_discovery as discovery
    from local_ai_hub.evidence import EvidenceStore

    root, source, digest, config = _publication_fixture(tmp_path, b"value = 1\n")
    original = EvidenceStore._hash_source_file
    hashes = []
    def counted(path):
        hashes.append(path)
        return original(path)
    monkeypatch.setattr(EvidenceStore, "_hash_source_file", staticmethod(counted))
    assert discovery.publish_source_business_page(config, str(root), source.name, digest) == {
        "status": "no_candidate", "next_offset": None}
    assert hashes == [source,source]
    assert not RepoKnowledgeStore(root).catalog()["records"]


def test_source_publication_continuation_reuses_extraction_and_keeps_page_boundary_hashes(tmp_path, monkeypatch):
    from local_ai_hub import repo_knowledge_discovery as discovery, source_business_guards
    from local_ai_hub.evidence import EvidenceStore

    data = b"".join((f"def fulfill_{i}(order):\n    if not order.paid:\n        raise PaymentRequired()\n    return order.ship()\n\n").encode()
                    for i in range(17))
    root, source, digest, config = _publication_fixture(tmp_path, data)
    extract = source_business_guards.source_business_rule_evidence
    save = RepoKnowledgeStore.save
    hash_source = EvidenceStore._hash_source_file
    extractions = []
    hashes = []
    save_hashes = []
    def counted_extract(*args, **kwargs):
        extractions.append(args[0])
        return extract(*args, **kwargs)
    def counted_hash(path):
        hashes.append(path)
        return hash_source(path)
    def counted_save(self, record, **kwargs):
        before = len(hashes)
        result = save(self,record,**kwargs)
        save_hashes.append(len(hashes)-before)
        return result
    monkeypatch.setattr(source_business_guards, "source_business_rule_evidence", counted_extract)
    monkeypatch.setattr(EvidenceStore, "_hash_source_file", staticmethod(counted_hash))
    monkeypatch.setattr(RepoKnowledgeStore,"save",counted_save)
    # Each guard contributes a rule and a process with a terminating raise
    # and a successful return. The second page crosses the kind boundary.
    offset = 0
    for next_offset, page_size in ((16, 16), (32, 16), (None, 2)):
        before_hashes, before_saves = len(hashes), len(save_hashes)
        page = discovery.publish_source_business_page(config, str(root), source.name, digest, offset=offset)
        assert page == {"status": "published", "next_offset": next_offset}
        assert extractions == [source]
        assert len(save_hashes) - before_saves == page_size
        assert len(hashes) - before_hashes - sum(save_hashes[before_saves:]) == 2
        assert hashes[before_hashes] == hashes[-1] == source
        offset = page["next_offset"]
    records = RepoKnowledgeStore(root).catalog()["records"]
    assert len(records) == 34
    for kind in ("business_rule", "process"):
        assert sum(row["record"]["kind"] == kind for row in records) == 17
    assert all(row["freshness"] == "matching_sources" for row in records)


def test_mutated_source_page_does_not_advance_actual_background_checkpoint(tmp_path, monkeypatch):
    from local_ai_hub import source_business_sequences
    from local_ai_hub.preprocess_cards import PreprocessCardsMixin
    from test_business_logic_adaptive_page_retry import _Page

    root, source, digest, config = _publication_fixture(tmp_path, _PROCESS_SOURCE, "z_orders.py")
    page = _Page(monkeypatch, lambda *_: pytest.fail("model not part of source publication"))
    try:
        page.root = str(root)
        page.config = config
        page._yield = lambda: False
        scan = {"status":"pending", "after_path":"a_prior.py", "scanned_files":1,
                "publication_path":source.name, "publication_digest":digest,"publication_offset":1}
        card = {"business_logic":{}, "business_source_scan":scan}
        page.con.execute("DELETE FROM file_refs")
        page.con.execute("INSERT INTO file_refs(root,path,content_hash,card_key) VALUES(?,?,?,?)",
                         (str(root),source.name,digest,"card"))
        page.con.execute("DELETE FROM project_cards")
        page.con.execute("INSERT INTO project_cards VALUES(?,?,?,0)",(str(root),"revision",json.dumps(card)))
        page.con.commit()
        original = source_business_sequences.source_call_sequence_processes
        def extract(path, expected, *, limit):
            cards = original(path, expected, limit=limit)
            path.write_bytes(_PROCESS_SOURCE+b"# changed\n")
            return cards
        monkeypatch.setattr(source_business_sequences,"source_call_sequence_processes",extract)
        current,card = page.observe()
        assert PreprocessCardsMixin._step_business_source_scan(page,str(root),current,card)
        _,updated=page.observe()
        status = updated["business_source_scan"]
        assert status["status"] == "publication_unavailable"
        assert status["last_publication_failure_code"] == "source_changed"
        for field in ("after_path","scanned_files","publication_path","publication_digest","publication_offset"):
            assert status[field] == scan[field]
        assert updated["business_logic"]["source_scan"]["status"] == "publication_unavailable"
        assert updated["business_logic"]["source_scan"]["last_failure_code"] == "source_changed"
        assert not RepoKnowledgeStore(root).catalog()["records"]
    finally:
        page.finish()
