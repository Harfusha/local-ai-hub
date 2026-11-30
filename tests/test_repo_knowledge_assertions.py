from __future__ import annotations

import hashlib
import json
import subprocess

import pytest

from local_ai_hub.repo_knowledge import RepoKnowledgeStore, build_finding_review
from local_ai_hub.repo_knowledge_assertions import inspect_source_assertion, validate_source_assertion
from local_ai_hub.repo_knowledge_quality import quality_report
from local_ai_hub.repo_knowledge_management import manage_repository_knowledge
from local_ai_hub.project_identity import repository_snapshot_id
from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError


def test_documented_intent_detects_current_source_literal_drift(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/.gitignore").write_text("local/\n", encoding="utf-8")
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }))
    doc = root / "requirements.md"
    doc.write_bytes(b"Paid orders may be rescheduled.\n")
    code = root / "settings.py"
    code.write_bytes(b"ALLOW_RESCHEDULE = False\n")
    record = {
        "schema_version": 1, "project_id": project, "kind": "business_rule", "id": "paid-reschedule",
        "payload": {"title": "Paid order policy", "statement": "Paid orders may be rescheduled",
                    "layer": "intended", "claim_key": "order.reschedule.paid", "claim_value": True,
                    "source_assertion": {"path": "settings.py", "format": "python_literal", "key": ["ALLOW_RESCHEDULE"]}},
        "provenance": {"origin_kind": "manual"}, "relations": [],
        "evidence": [{"schema_version": 1, "path": "requirements.md",
                      "content_digest": hashlib.sha256(doc.read_bytes()).hexdigest(), "start_line": 1, "end_line": 1}],
    }
    store = RepoKnowledgeStore(root)
    store.save(record, expected_revision="", owner="operator", idempotency_key="rule", authorize_write=lambda: True)
    catalog = store.catalog()
    from local_ai_hub.repo_knowledge_quality import knowledge_impact
    from local_ai_hub.repo_knowledge import query_repository_knowledge

    assert knowledge_impact(catalog, ["settings.py"])["impacts"][0]["id"] == "paid-reschedule"
    query_result = query_repository_knowledge({}, {"root": str(root), "query": "paid order"})
    assert query_result["records"][0]["source_assertion"]["status"] == "mismatch"
    rule_path = root / ".local-ai-hub/knowledge/rules/paid-reschedule.json"
    rule_bytes = rule_path.read_bytes()
    first_report = quality_report(catalog)
    second_report = quality_report(catalog)
    assert second_report == first_report
    assert len(first_report["findings"]) == 1
    assert rule_path.read_bytes() == rule_bytes
    finding = first_report["findings"][0]
    assert finding["type"] == "source_literal_mismatch"
    assert finding["expected"] is True and finding["actual"] is False
    review = build_finding_review(catalog, finding["id"], finding["subject_digest"], "expected", "Temporary deviation")
    store.save(review, expected_revision="", owner="operator", idempotency_key="review", authorize_write=lambda: True)
    assert quality_report(store.catalog())["findings"][0]["review_disposition"] == "expected"
    code.write_bytes(b"# Changed implementation\nALLOW_RESCHEDULE = False\n")
    changed = quality_report(store.catalog())["findings"][0]
    assert changed["id"] == finding["id"] and changed["subject_digest"] != finding["subject_digest"]
    assert changed["review_disposition"] == "needs_revalidation"
    code.write_bytes(b"ALLOW_RESCHEDULE = True\n")
    assert not quality_report(store.catalog())["findings"]


def test_dynamic_and_private_assertions_never_execute(tmp_path):
    source = tmp_path / "settings.py"
    source.write_text("FLAG = False\nif condition:\n    FLAG = True\n", encoding="utf-8")
    assertion = {"path": "settings.py", "format": "python_literal", "key": ["FLAG"]}
    assert inspect_source_assertion(tmp_path, assertion, True)["status"] == "unknown"
    source.write_text("FLAG = __import__('os').system('not executed')\n", encoding="utf-8")
    assert inspect_source_assertion(tmp_path, assertion, True)["status"] == "unknown"
    with pytest.raises(RepoPlanValidationError):
        validate_source_assertion({**assertion, "path": ".local-ai-hub/local/settings.py"})


def test_business_verification_target_is_static_and_reopens_on_source_change(tmp_path):
    from local_ai_hub.repo_knowledge import query_repository_knowledge
    from local_ai_hub.repo_knowledge_quality import knowledge_impact, build_remediation_contract

    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    doc = root / "requirements.md"
    doc.write_bytes(b"Order processing must be tested.\n")
    source = root / "test_order.py"
    source.write_text("raise RuntimeError('do not execute')\n", encoding="utf-8")
    record = {
        "schema_version": 1, "project_id": project, "kind": "business_rule", "id": "order-check",
        "payload": {"title": "Order verification", "statement": "Order processing must be tested",
                    "layer": "intended", "verification_targets": [
                        {"path": "test_order.py", "symbol": "test_order"}
                    ]},
        "provenance": {"origin_kind": "manual"}, "relations": [],
        "evidence": [{"schema_version": 1, "path": "requirements.md",
                      "content_digest": hashlib.sha256(doc.read_bytes()).hexdigest(), "start_line": 1, "end_line": 1}],
    }
    store = RepoKnowledgeStore(root)
    store.save(record, expected_revision="", owner="operator", idempotency_key="rule", authorize_write=lambda: True)
    catalog = store.catalog()
    finding = quality_report(catalog)["findings"][0]
    assert finding["type"] == "verification_target_missing"
    assert finding["runtime_verified"] is False
    assert knowledge_impact(catalog, ["test_order.py"])["impacts"][0]["id"] == "order-check"
    assert "test_order.py" in build_remediation_contract(catalog, finding["id"], finding["subject_digest"])["description"]
    source.write_text("# new file revision\nraise RuntimeError('do not execute')\n", encoding="utf-8")
    changed = quality_report(store.catalog())["findings"][0]
    assert changed["id"] == finding["id"] and changed["subject_digest"] != finding["subject_digest"]
    source.write_text("def test_order():\n    raise RuntimeError('not executed')\n", encoding="utf-8")
    assert quality_report(store.catalog())["findings"] == []
    result = query_repository_knowledge({}, {"root": str(root), "query": "order verification"})
    target = result["records"][0]["verification_targets"][0]
    assert target["status"] == "declared"
    assert target["runtime_verified"] is False


def test_verified_remediation_resolution_is_reported_and_reopens(tmp_path):
    from local_ai_hub.repo_knowledge_quality import build_remediation_contract
    from local_ai_hub.repo_project_tasks import build_project_task_record

    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    subprocess.run(["git", "init", "-b", "main", str(root)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.invalid"], check=True)
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/.gitignore").write_text("local/\n", encoding="utf-8")
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    doc = root / "requirements.md"
    doc.write_text("Order processing must be tested.\n", encoding="utf-8")
    source = root / "test_order.py"
    source.write_text("raise RuntimeError('do not execute')\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub", "requirements.md", "test_order.py"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "--quiet", "-m", "initial sources"], check=True)
    store = RepoKnowledgeStore(root)
    store.save({
        "schema_version": 1, "project_id": project, "kind": "business_rule", "id": "order-check",
        "payload": {"title": "Order verification", "statement": "Order processing must be tested",
                    "layer": "intended", "verification_targets": [{"path": "test_order.py", "symbol": "test_order"}]},
        "provenance": {"origin_kind": "manual"}, "relations": [],
        "evidence": [{"schema_version": 1, "path": "requirements.md",
                      "content_digest": hashlib.sha256(doc.read_bytes()).hexdigest(), "start_line": 1, "end_line": 1}],
    }, expected_revision="", owner="operator", idempotency_key="rule", authorize_write=lambda: True)
    finding = quality_report(store.catalog())["findings"][0]
    contract = build_remediation_contract(store.catalog(), finding["id"], finding["subject_digest"])
    source.write_text("def test_order():\n    assert True\n", encoding="utf-8")
    verified_revision = repository_snapshot_id(root)
    task = build_project_task_record(store, {
        "task_id": "task-remediation-verified", "status": "completed", "contract": contract,
        "checkpoint": {"phase": "completed", "next_action": "", "blockers": [], "affected_paths": []},
        "historical_verification": [{
            "criterion_digest": hashlib.sha256(criterion.encode()).hexdigest(),
            "revision_digest": hashlib.sha256(b"receipt-revision").hexdigest(),
            "source_snapshot_digest": verified_revision,
            "evidence_type": "test", "reported_pass": True,
        } for criterion in contract["acceptance_criteria"]],
    })
    store.save(task, expected_revision="", owner="agent", idempotency_key="task", authorize_write=lambda: True)

    resolved = manage_repository_knowledge(
        {}, {"action": "audit", "root": str(root)}, authorize_operator_write=lambda: False,
    )
    assert resolved["resolutions"] == [{
        "finding_id": finding["id"], "subject_digest": finding["subject_digest"],
        "task_id": "task-remediation-verified", "status": "resolved_verified",
    }], resolved
    stale = quality_report(store.catalog(), project_tasks=[task], repository_revision="c" * 64)
    assert stale["resolutions"][0]["status"] == "needs_revalidation"

    source.write_text("raise RuntimeError('do not execute')\n", encoding="utf-8")
    reopened = manage_repository_knowledge(
        {}, {"action": "audit", "root": str(root)}, authorize_operator_write=lambda: False,
    )
    assert reopened["resolutions"][0]["status"] == "reopened"
    assert any(item["id"] == finding["id"] for item in reopened["findings"])


def test_verification_targets_reject_private_paths_commands_and_duplicates(tmp_path):
    from local_ai_hub.repo_knowledge_assertions import validate_verification_targets, inspect_verification_target

    target = {"path": "test_order.py", "symbol": "TestOrder.test_order"}
    for invalid in [
        {**target, "path": "../test_order.py"},
        {**target, "path": ".local-ai-hub/local/test_order.py"},
        {**target, "symbol": "test_order; echo hello"},
    ]:
        with pytest.raises(RepoPlanValidationError):
            validate_verification_targets([invalid])
    with pytest.raises(RepoPlanValidationError):
        validate_verification_targets([target, target])
    source = tmp_path / "test_order.py"
    source.write_text("class TestOrder:\n    async def test_order(self):\n        pass\n", encoding="utf-8")
    assert inspect_verification_target(tmp_path, target)["status"] == "declared"
    source.write_text("invalid python (", encoding="utf-8")
    assert inspect_verification_target(tmp_path, target)["status"] == "unknown"
