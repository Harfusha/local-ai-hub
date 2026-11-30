from __future__ import annotations

import hashlib
import json

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_discovery import publish_file_card_candidate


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


def test_candidate_is_opt_in_source_bound_and_preserves_human_edit(tmp_path):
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
    assert publish_file_card_candidate({}, str(root), "order.py", digest, card, "model") == "not_authorized"
    assert publish_file_card_candidate({"security": {"knowledge_auto_publish_roots": [str(tmp_path)]}},
                                       str(root), "order.py", digest, card, "model") == "not_authorized"
    config = {"security": {"knowledge_auto_publish_roots": [str(root)]}}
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
    config = {"security": {"knowledge_auto_publish_roots": [str(root)]}}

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
    config = {"security": {"knowledge_auto_publish_roots": [str(root)]}}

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
    config = {"security": {"knowledge_auto_publish_roots": [str(root)]}}
    card = {"evidence": [{"field": "purpose", "value": "Paid order", "quote": "missing code"}]}
    assert publish_file_card_candidate(config, str(root), "order.py", digest, card, "model") == "no_candidate"
    assert RepoKnowledgeStore(root).catalog()["records"] == []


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
    config = {"security": {"knowledge_auto_publish_roots": [str(root)]}}

    assert publish_file_card_candidate(config, str(root), "order.py", digest, card, "model") == "no_candidate"
    assert RepoKnowledgeStore(root).catalog()["records"] == []
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130


def test_process_flow_candidate_is_source_bound_opt_in_and_preserves_human_edit(tmp_path):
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
    config = {"security": {"knowledge_auto_publish_roots": [str(root)]}}
    assert publish_process_card_candidate({}, str(root), "order.py", digest, card, "model") == "not_authorized"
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
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
=======
>>>>>>> codex/pr9-v4-master-publish
