from __future__ import annotations

import json

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_management import manage_repository_knowledge
from local_ai_hub.agent_tasks import GoalContract


def _canonical_task_contract(goal: str, criterion: str, evidence_type: str = "source_review") -> dict:
    return GoalContract(
        goal=goal,
        acceptance_criteria=(criterion,),
        slo_profile={"verified_execution": {
            "version": 1,
            "units": {criterion: {"evidence_type": evidence_type}},
        }},
    ).to_dict()


def test_preview_requires_current_revision_and_explicit_authorized_save(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }))
    record = {"schema_version": 1, "project_id": project, "kind": "business_rule", "id": "rule",
              "payload": {"title": "Rule", "statement": "Current intent", "layer": "intended"},
              "provenance": {"origin_kind": "manual"}, "evidence": [], "relations": []}
    request = {"root": str(root), "action": "preview_edit", "record": record, "expected_revision": ""}
    preview = manage_repository_knowledge({}, request, authorize_operator_write=lambda: False)
    assert preview["success"] and preview["before"] is None
    assert not (root / ".local-ai-hub/local").exists()
    apply = {**request, "action": "save_edit", "preview_digest": preview["preview_digest"],
             "operation_id": "op1", "apply": True}
    assert manage_repository_knowledge({}, apply, authorize_operator_write=lambda: False)["status_code"] == 403
    changed = {**record, "payload": {**record["payload"], "statement": "Changed after preview"}}
    assert manage_repository_knowledge({}, {**apply, "record": changed}, authorize_operator_write=lambda: True)["status_code"] == 409
    assert manage_repository_knowledge({}, apply, authorize_operator_write=lambda: True)["success"]
    assert RepoKnowledgeStore(root).get("business_rule", "rule")["record"] == record
    assert manage_repository_knowledge({}, request, authorize_operator_write=lambda: True)["status_code"] == 409
    report = manage_repository_knowledge({}, {"root": str(root), "action": "audit"}, authorize_operator_write=lambda: False)
    assert report["findings"][0]["type"] == "unverified_knowledge"
    assert manage_repository_knowledge({"security": {"allowed_roots": []}}, request,
                                       authorize_operator_write=lambda: True)["status_code"] == 403


def test_handoff_inventory_includes_only_valid_project_records(tmp_path):
    import hashlib

    from local_ai_hub.repo_task_handoff import list_task_handoffs

    root = tmp_path / "repo"
    directory = root / ".local-ai-hub/agent-os/handoffs"
    directory.mkdir(parents=True)
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    origin = "task-original"
    handoff_id = "handoff-" + hashlib.sha256(origin.encode()).hexdigest()[:24]
    record = {
        "schema_version": 1, "project_id": project, "kind": "handoff", "id": handoff_id,
        "payload": {
            "origin_task_id": origin, "historical_status": "planned",
            "contract": {"goal": "Resume work", "description": "", "acceptance_criteria": [],
                         "non_goals": [], "constraints": [], "risk_profile": "normal"},
            "checkpoint": {"phase": "", "next_action": "", "blockers": [], "affected_paths": []},
        },
        "provenance": {"origin_kind": "manual"}, "evidence": [], "relations": [],
    }
    (directory / (handoff_id + ".json")).write_text(json.dumps(record), encoding="utf-8")
    (directory / "invalid.json").write_text("not JSON", encoding="utf-8")
    result = list_task_handoffs(RepoKnowledgeStore(root))
    assert result["complete"] is False
    assert result["issues"] == ["invalid_or_unavailable_handoff"]
    assert len(result["handoffs"]) == 1
    item = result["handoffs"][0]
    assert item["id"] == handoff_id
    assert item["requires_revalidation"] is True
    assert item["revision"]
    request = {"root": str(root), "action": "handoff_list", "limit": 32}
    response = manage_repository_knowledge({}, request, authorize_operator_write=lambda: False)
    assert response["success"] is True
    assert response["handoffs"] == result["handoffs"]
    preview_request = {"root": str(root), "action": "preview_handoff_resume",
                       "handoff_id": handoff_id, "expected_revision": item["revision"]}
    preview = manage_repository_knowledge({}, preview_request, authorize_operator_write=lambda: False)
    assert preview["success"] is True
    assert preview["requires_revalidation"] is True
    assert preview["contract"]["goal"] == "Resume work"
    assert "verification_receipts" not in preview["contract"]
    assert preview["historical_verification"] == []
    assert preview["preview_digest"]
    assert manage_repository_knowledge(
        {}, {**preview_request, "expected_revision": "0" * 64}, authorize_operator_write=lambda: False
    )["status_code"] == 409
    assert manage_repository_knowledge(
        {"security": {"allowed_roots": []}}, preview_request, authorize_operator_write=lambda: False
    )["status_code"] == 403
    assert manage_repository_knowledge(
        {"security": {"allowed_roots": []}}, request, authorize_operator_write=lambda: False
    )["status_code"] == 403
    assert not (root / ".local-ai-hub/local").exists()


def test_handoff_preflight_rejects_vee_tasks_without_publishing(tmp_path):
    import pytest

    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
    from local_ai_hub.repo_task_handoff import build_task_handoff, preflight_task_handoffs

    root = tmp_path / "repo"
    directory = root / ".local-ai-hub/agent-os/handoffs"
    directory.mkdir(parents=True)
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    store = RepoKnowledgeStore(root)

    task = {
        "task_id": "task-vee", "status": "planned", "repo_root": str(root),
        "contract": _canonical_task_contract("Private task details", "review safe changes"),
        "checkpoint": {},
    }
    with pytest.raises(RepoPlanValidationError, match="custom SLO profile"):
        build_task_handoff(store, task)
    result = preflight_task_handoffs(store, [task], inventory_complete=False)
    assert not result["complete"]
    assert not result["runtime_state_imported"]
    assert len(result["records"]) == 1
    assert result["records"][0]["state"] == "blocked_invalid_or_out_of_scope"
    assert not list(directory.iterdir())
    assert not (root / ".local-ai-hub/local").exists()


def test_vee_portable_handoff_rejects_before_receipt_projection(tmp_path):
    from local_ai_hub.repo_task_handoff import build_task_handoff
    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
    import pytest

    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    store = RepoKnowledgeStore(root)
    task = {
        "task_id": "task-demo", "status": "completed", "repo_root": str(root),
        "contract": _canonical_task_contract("Review the order", "Run order tests", "test"),
        "checkpoint": {},
    }
    with pytest.raises(RepoPlanValidationError, match="custom SLO profile"):
        build_task_handoff(store, task)


def test_vee_handoff_rejects_without_changing_uncommitted_source(tmp_path):
    import shutil
    import subprocess
    import pytest

    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
    from local_ai_hub.repo_task_handoff import build_task_handoff

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "repo"
    root.mkdir()

    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], check=True,
                              capture_output=True, timeout=15).stdout

    git("init")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    source = root / "order.py"
    source.write_bytes(b"paid = False\n")
    git("add", ".")
    git("commit", "-m", "base")
    source.write_bytes(b"paid = True\n")
    before = git("status", "--porcelain")
    task = {
        "task_id": "task-1", "repo_root": str(root), "status": "blocked",
        "contract": _canonical_task_contract("Fix order", "inspect order behavior"),
        "checkpoint": {"affected_paths": ["order.py"]},
    }

    with pytest.raises(RepoPlanValidationError, match="custom SLO profile"):
        build_task_handoff(RepoKnowledgeStore(root), task)
    assert git("status", "--porcelain") == before
    assert source.read_bytes() == b"paid = True\n"
    assert not (root / ".local-ai-hub/agent-os/handoffs").exists()

def test_vee_handoff_rejects_before_private_source_export(tmp_path):
    import shutil
    import subprocess
    import pytest

    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
    from local_ai_hub.repo_task_handoff import build_task_handoff

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "-C", str(root), "init"], check=True, capture_output=True, timeout=15)
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    (root / "untracked.py").write_bytes(b"data")
    (root / ".env").write_bytes(b"example")
    subprocess.run(["git", "-C", str(root), "add", ".env"], check=True, capture_output=True, timeout=15)
    task = {
        "task_id": "task-private", "repo_root": str(root), "status": "planned",
        "contract": _canonical_task_contract("Review source", "review untracked changes"),
        "checkpoint": {"affected_paths": ["untracked.py", ".env"]},
    }

    with pytest.raises(RepoPlanValidationError, match="custom SLO profile"):
        build_task_handoff(RepoKnowledgeStore(root), task)
    assert (root / ".env").read_bytes() == b"example"
    assert (root / "untracked.py").read_bytes() == b"data"
    assert not (root / ".local-ai-hub/agent-os/handoffs").exists()

def test_agent_state_inventory_reads_only_schema_and_rejects_unknown_fields(tmp_path):
    import sqlite3
    from contextlib import closing

    from local_ai_hub.agent_state_inventory import inspect_agent_state_inventory

    db = tmp_path / "agent_state.sqlite"
    assert inspect_agent_state_inventory(tmp_path)["reason"] == "database_unavailable"
    assert not db.exists()
    with closing(sqlite3.connect(db)) as con:
        con.execute("""CREATE TABLE agent_tasks_projection (
            task_id TEXT PRIMARY KEY, status TEXT NOT NULL, owner TEXT NOT NULL,
            lease_id TEXT NOT NULL, contract TEXT NOT NULL, context TEXT NOT NULL,
            checkpoint TEXT NOT NULL, receipts TEXT NOT NULL, heartbeat_expires_at REAL NOT NULL,
            created_at REAL NOT NULL, updated_at REAL NOT NULL)""")
        con.execute("INSERT INTO agent_tasks_projection VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    ("task-a", "planned", "private-owner", "private-lease", "private-contract",
                     "{}", "{}", "{}", 0, 0, 0))
        con.commit()
    before = db.read_bytes()
    report = inspect_agent_state_inventory(tmp_path)
    assert report["success"] and report["complete"]
    assert not report["canonical_cutover_supported"]
    assert not report["row_values_read"]
    assert not report["classification_is_export_authority"]
    fields = {row["field"]: row["classification"] for row in report["tables"][0]["fields"]}
    assert fields["contract"] == "G+L"
    assert fields["lease_id"] == "L"
    assert fields["receipts"] == "L"
    assert "private-contract" not in str(report) and "private-lease" not in str(report)
    assert db.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["agent_state.sqlite"]
    with closing(sqlite3.connect(db)) as con:
        con.execute("ALTER TABLE agent_tasks_projection ADD COLUMN new_durable_field TEXT")
        con.execute("CREATE TABLE new_store (value TEXT)")
        con.commit()
    report = inspect_agent_state_inventory(tmp_path)
    assert report["success"] and not report["complete"]
    rows = {row["table"]: row for row in report["tables"]}
    assert rows["new_store"]["state"] == "unclassified"
    assert {"field": "new_durable_field", "classification": "unclassified"} in rows["agent_tasks_projection"]["fields"]
    sidecar = tmp_path / "agent_state.sqlite-wal"
    sidecar.write_bytes(b"pending")
    assert inspect_agent_state_inventory(tmp_path)["reason"] == "offline_snapshot_required"
    assert sidecar.read_bytes() == b"pending"


def test_batch_http_requires_exact_scope_authorization_and_reviewed_content(tmp_path):
    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    record = {"schema_version": 1, "project_id": project, "kind": "business_rule", "id": "rule",
              "payload": {"title": "Rule", "statement": "Current intent", "layer": "intended"},
              "provenance": {"origin_kind": "manual"}, "evidence": [], "relations": []}
    records = [{"record": record, "expected_revision": ""},
               {"record": {**record, "id": "other-rule"}, "expected_revision": ""}]
    request = {"root": str(root), "action": "preview_batch", "records": records}
    preview = manage_repository_knowledge({}, request, authorize_operator_write=lambda: False)
    assert preview["success"]
    assert not (root / ".local-ai-hub/local").exists()
    apply = {**request, "action": "save_batch", "preview_digest": preview["preview_digest"],
             "operation_id": "batch", "apply": True}
    assert manage_repository_knowledge({}, apply, authorize_operator_write=lambda: False)["status_code"] == 403
    assert manage_repository_knowledge(
        {"security": {"allowed_roots": []}}, apply, authorize_operator_write=lambda: True
    )["status_code"] == 403
    assert manage_repository_knowledge(
        {}, {**apply, "records": records[:1]}, authorize_operator_write=lambda: True
    )["status_code"] == 409
    result = manage_repository_knowledge({}, apply, authorize_operator_write=lambda: True)
    assert result["success"] and len(result["file_revisions"]) == 2
    assert not result["canonical_cutover_supported"]
    assert RepoKnowledgeStore(root).get("business_rule", "rule")["record"] == record
