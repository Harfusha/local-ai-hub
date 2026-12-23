from __future__ import annotations

import json
import hashlib
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
import subprocess

import pytest

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_tasks import build_project_task_record
from local_ai_hub.repo_project_memory import build_project_memory_record, list_project_memory
from local_ai_hub.repo_project_incidents import build_project_incident_record
from local_ai_hub.repo_agent_state import rebuild_agent_state_projection, ensure_agent_os_layout
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_tasks import TaskStore
from local_ai_hub.agent_incidents import IncidentStore, ToolOutcome
from local_ai_hub.repo_plan.workspace import RepoPlanWorkspace
from local_ai_hub.repo_knowledge_quality import quality_report
from local_ai_hub.repo_knowledge import build_finding_review
from local_ai_hub.repo_project_tasks import list_project_tasks


def _rebuild_in_fresh_process(root: Path, state: Path):
    script = (
        "import json, sys; from pathlib import Path; "
        "from local_ai_hub.repo_agent_state import rebuild_agent_state_projection; "
        "print(json.dumps(rebuild_agent_state_projection(Path(sys.argv[1]), Path(sys.argv[2]))))"
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, str(root), str(state)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    return json.loads(result.stdout)


def test_e2e_git_first_multi_clone_collaboration(tmp_path: Path):
    """End-to-end scenario:
    1. Node A creates and publishes canonical task, memory, and incident under .local-ai-hub/
    2. Node A's private SQLite state contains transient leases and session data
    3. Node B clones the repository without local server state
    4. Node B has NO SQLite database initially
    5. Node B executes projection rebuild
    6. Node B gets full project intelligence without any of Node A's private leases or tokens
    """
    # Node A setup
    repo_a = tmp_path / "repo_a"
    repo_a.mkdir()
    (repo_a / ".local-ai-hub").mkdir()
    (repo_a / ".local-ai-hub/.gitignore").write_text("local/\n", encoding="utf-8")
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (repo_a / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    ensure_agent_os_layout(repo_a)
    subprocess.run(["git", "init", "--quiet", str(repo_a)], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_a), "add", ".local-ai-hub/project.json",
                    ".local-ai-hub/.gitignore"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_a), "-c", "user.name=Agent A", "-c",
                    "user.email=agent-a@example.invalid", "commit", "--quiet", "-m",
                    "enroll project"], check=True, timeout=15)
    store_a = RepoKnowledgeStore(repo_a)

    # Node A publishes canonical records
    t = build_project_task_record(store_a, {
        "task_id": "task-collab-v4",
        "status": "active",
        "contract": {"goal": "Distributed Agent OS", "description": "", "acceptance_criteria": ["multi-node ok"], "non_goals": [], "constraints": [], "risk_profile": "critical"},
        "checkpoint": {"phase": "testing", "next_action": "e2e verify", "blockers": [], "affected_paths": []},
    })
    store_a.save(t, expected_revision="", owner="agent-a", idempotency_key="task-collab-v4",
                 authorize_write=lambda: True)

    m = build_project_memory_record(store_a, {
        "record_id": "mem-shared-rule",
        "kind": "rule",
        "scope": "project",
        "key": "git_first_policy",
        "value": "Shared state must be in git, runtime leases stay in sqlite",
    })
    store_a.save(m, expected_revision="", owner="agent-a", idempotency_key="mem-shared-rule",
                 authorize_write=lambda: True)

    direct_incident_id = "inc-shared-direct-fix"
    direct_incident = build_project_incident_record(store_a, {
        "incident_id": direct_incident_id,
        "operation_class": "agent",
        "error_class": "PermissionError",
        "signature_hash": hashlib.sha256(b"direct shared incident").hexdigest(),
        "resolved": True,
        "verified_fix": "Set umask and enforce safe directory permissions",
    })
    store_a.save(direct_incident, expected_revision="", owner="agent-a", idempotency_key=direct_incident_id,
                 authorize_write=lambda: True)
    incident_store_a = IncidentStore(AgentStateStore(tmp_path / "incident-state-a" / "agent_state.sqlite"))
    incident = incident_store_a.capture(ToolOutcome(
        tool_name="agent", command="write project file", error="PermissionError: permission denied",
        exit_code=1, state_revision="rev-published", repository_root=str(repo_a),
    ))
    assert incident is not None
    incident = incident_store_a.resolve(
        incident.incident_id,
        verified_fix="Set umask and enforce safe directory permissions",
        root=str(repo_a),
    )
    subprocess.run(["git", "-C", str(repo_a), "add", ".local-ai-hub/project.json",
                    ".local-ai-hub/.gitignore", ".local-ai-hub/agent-os"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_a), "-c", "user.name=Agent A", "-c",
                    "user.email=agent-a@example.invalid", "commit", "--quiet", "-m",
                    "publish project intelligence"], check=True, timeout=15)

    # Node A local SQLite has private lease
    state_a = tmp_path / "state_a"
    state_a.mkdir()
    db_a = state_a / "agent_state.sqlite"
    with closing(sqlite3.connect(db_a)) as con:
        con.execute("CREATE TABLE leases (lease_id TEXT, owner TEXT, root TEXT)")
        con.execute("INSERT INTO leases VALUES ('lease-private-node-a', 'worker-a', ?)", (str(repo_a),))
        con.commit()

    # Node B uses a real Git clone (only published, tracked project records)
    repo_b = tmp_path / "repo_b"
    subprocess.run(["git", "clone", "--quiet", str(repo_a), str(repo_b)], check=True, timeout=15)

    # Node B has fresh, empty server state
    state_b = tmp_path / "state_b"
    state_b.mkdir()
    db_b = state_b / "agent_state.sqlite"
    with closing(sqlite3.connect(db_b)) as con:
        con.execute("CREATE TABLE agent_tasks_projection (task_id TEXT PRIMARY KEY, status TEXT, contract TEXT, checkpoint TEXT, context TEXT, owner TEXT, lease_id TEXT, receipts TEXT, created_at REAL, updated_at REAL, heartbeat_expires_at REAL)")
        con.execute("CREATE TABLE agent_memory_records (record_id TEXT PRIMARY KEY, kind TEXT, scope TEXT, key TEXT, value TEXT, confidence REAL, source TEXT, sensitivity TEXT, quarantine_reason TEXT, created_at REAL, updated_at REAL, scope_id TEXT, provenance TEXT, evidence_ids TEXT, contradicts_record_id TEXT, supersedes_record_id TEXT, expires_at REAL, status TEXT)")
        con.execute("CREATE TABLE agent_incidents (incident_id TEXT PRIMARY KEY, operation_class TEXT, error_class TEXT, signature_hash TEXT, resolved INTEGER, redacted_message TEXT, root_cause TEXT, verified_fix TEXT, confidence REAL, affected_paths TEXT, created_at REAL, updated_at REAL, state_revision INTEGER, attempts INTEGER, evidence_ids TEXT, repository_key TEXT, ignored INTEGER, expires_at REAL)")
        con.execute("CREATE TABLE leases (lease_id TEXT, owner TEXT, root TEXT)")
        con.commit()

    # Node B runs rebuild from Git
    rebuild_res = _rebuild_in_fresh_process(repo_b, state_b)
    assert rebuild_res["success"]
    assert rebuild_res["rebuilt"]["tasks"] == 1
    assert rebuild_res["rebuilt"]["memory"] == 1
    assert rebuild_res["rebuilt"]["incidents"] == 2
    restarted = _rebuild_in_fresh_process(repo_b, state_b)
    assert restarted["success"]
    assert restarted["rebuilt"] == rebuild_res["rebuilt"]

    # Restore the clone's private projection without affecting its sibling.
    # Inspect the restored database before rebuilding it again.
    from tools.state_migrations import _make_backup, restore_state_backup

    backup = _make_backup(state_b, 1)
    with closing(sqlite3.connect(db_b)) as con:
        con.execute("DELETE FROM agent_tasks_projection WHERE task_id='task-collab-v4'")
        con.commit()
    failed = restore_state_backup(state_b, backup)
    assert failed is not None and failed.is_dir()
    with closing(sqlite3.connect(failed / "agent_state.sqlite")) as con:
        assert con.execute("SELECT status FROM agent_tasks_projection WHERE task_id='task-collab-v4'").fetchone() is None
    with closing(sqlite3.connect(db_b)) as con:
        assert con.execute("SELECT status FROM agent_tasks_projection WHERE task_id='task-collab-v4'").fetchone() == ("active",)
        assert con.execute("SELECT COUNT(*) FROM leases").fetchone() == (0,)
    with closing(sqlite3.connect(db_a)) as con:
        assert con.execute("SELECT lease_id FROM leases").fetchone() == ("lease-private-node-a",)
    restored_restart = _rebuild_in_fresh_process(repo_b, state_b)
    assert restored_restart["success"]
    assert restored_restart["rebuilt"] == rebuild_res["rebuilt"]

    decision_state = tmp_path / "state_decision"
    assert rebuild_agent_state_projection(repo_b, decision_state)["success"] is True

    # Verify Node B state
    with closing(sqlite3.connect(db_b)) as con:
        # Task is present
        task_row = con.execute("SELECT status FROM agent_tasks_projection WHERE task_id='task-collab-v4'").fetchone()
        assert task_row[0] == "active"

        # Memory is present
        mem_row = con.execute("SELECT value FROM agent_memory_records WHERE record_id='mem-shared-rule'").fetchone()
        assert "Shared state must be in git" in mem_row[0]

        # Incident is present
        inc_row = con.execute("SELECT verified_fix FROM agent_incidents WHERE incident_id=?", (incident.incident_id,)).fetchone()
        assert inc_row[0] == "Set umask and enforce safe directory permissions"
        direct_inc_row = con.execute(
            "SELECT verified_fix FROM agent_incidents WHERE incident_id=?", (direct_incident_id,),
        ).fetchone()
        assert direct_inc_row[0] == "Set umask and enforce safe directory permissions"

        # Leases from Node A are ABSENT
        leases = con.execute("SELECT COUNT(*) FROM leases").fetchone()[0]
        assert leases == 0

    # A Git checkout update must override the stale local projection for decisions.
    subprocess.run(["git", "-C", str(repo_b), "config", "user.name", "Agent B"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_b), "config", "user.email", "agent-b@example.invalid"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_b), "switch", "-c", "incident-update"], check=True, timeout=15)
    updated_incident = build_project_incident_record(RepoKnowledgeStore(repo_b), {
        "incident_id": incident.incident_id,
        "operation_class": incident.operation_class,
        "error_class": incident.error_class,
        "signature_hash": incident.fingerprint.signature_hash,
        "state_revision": "rev-current",
        "resolved": False,
        "redacted_message": "permission error repeated on current revision",
    })
    incident_path = repo_b / ".local-ai-hub" / "agent-os" / "incidents" / f"{incident.incident_id}.json"
    incident_path.write_text(json.dumps(updated_incident) + "\n", encoding="utf-8")
    subprocess.run([
        "git", "-C", str(repo_b), "add", str(incident_path.relative_to(repo_b)),
    ], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_b), "commit", "--quiet", "-m", "update incident knowledge"], check=True, timeout=15)

    decision_db = decision_state / "agent_state.sqlite"
    decision = IncidentStore(AgentStateStore(decision_db)).retry_decision(
        incident.fingerprint,
        "rev-current", root=str(repo_b),
    )
    assert decision.action == "stop"
    with closing(sqlite3.connect(decision_db)) as con:
        assert con.execute("SELECT resolved FROM agent_incidents WHERE incident_id=?", (incident.incident_id,)).fetchone() == (1,)


def test_e2e_ups_01_real_clone_shares_business_records_plans_findings_and_tasks(tmp_path: Path):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_tasks import GoalContract, TaskStore
    from local_ai_hub.agent_verification import VerificationStore
    from local_ai_hub.artifacts import ArtifactStore
    from local_ai_hub.command_broker import CommandBroker
    from local_ai_hub.repo_task_handoff import (
        attach_historical_verification,
        attach_source_dependencies,
        build_task_handoff,
        handoff_resume_contract,
    )

    repo_a = tmp_path / "developer-a"
    repo_a.mkdir()
    control = repo_a / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    project_id = "5a1b8fb8-6c94-4b0d-a0d1-8429e22de274"
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    (repo_a / "policy.md").write_text("Paid orders may be rescheduled.\n", encoding="utf-8")
    (repo_a / "billing.py").write_text("ALLOW_PAID_RESCHEDULE = False\n", encoding="utf-8")
    (repo_a / "test_billing_policy.py").write_text(
        "from billing import ALLOW_PAID_RESCHEDULE\n"
        "def test_paid_order_policy():\n"
        "    assert ALLOW_PAID_RESCHEDULE is True\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-b", "main", str(repo_a)], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_a), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_a), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                   check=True, timeout=15)

    store_a = RepoKnowledgeStore(repo_a)
    process = {
        "schema_version": 1, "project_id": project_id, "kind": "process", "id": "process-paid-orders",
        "payload": {
            "title": "Paid order rescheduling", "statement": "Check payment state before rescheduling.",
            "layer": "intended", "flow": {
                "entry": "check-payment",
                "steps": [
                    {"id": "check-payment", "title": "Check payment", "kind": "decision"},
                    {"id": "reschedule", "title": "Reschedule order", "kind": "action"},
                    {"id": "finish", "title": "Finish", "kind": "terminal"},
                ],
                "transitions": [
                    {"from": "check-payment", "to": "reschedule", "condition": "eligible"},
                    {"from": "reschedule", "to": "finish", "condition": "updated"},
                ],
            },
        },
        "provenance": {"origin_kind": "manual"}, "evidence": [], "relations": [],
    }
    evidence = [{
        "schema_version": 1, "path": "policy.md",
        "content_digest": hashlib.sha256((repo_a / "policy.md").read_bytes()).hexdigest(),
        "start_line": 1, "end_line": 1,
    }]
    rule = {
        "schema_version": 1, "project_id": project_id, "kind": "business_rule", "id": "rule-paid-reschedule",
        "payload": {
            "title": "Paid order policy", "statement": "Paid orders may be rescheduled.",
            "layer": "intended", "claim_key": "order.reschedule.paid", "claim_value": True,
            "source_assertion": {"path": "billing.py", "format": "python_literal", "key": ["ALLOW_PAID_RESCHEDULE"]},
        },
        "provenance": {"origin_kind": "manual"}, "evidence": evidence, "relations": [],
    }
    for record in (process, rule):
        store_a.save(record, expected_revision="", owner="developer-a",
                     idempotency_key=f"ups01-{record['id']}", authorize_write=lambda: True)
    decision = build_project_memory_record(store_a, {
        "record_id": "decision-paid-reschedule", "kind": "decision", "scope": "project",
        "key": "order.reschedule.paid", "value": "Paid orders must retain their payment state.",
        "source": "operator", "sensitivity": "internal", "evidence": evidence,
    })
    store_a.save(decision, expected_revision="", owner="developer-a", idempotency_key="ups01-decision",
                 authorize_write=lambda: True)
    task = build_project_task_record(store_a, {
        "task_id": "task-paid-order-reschedule", "status": "planned",
        "contract": GoalContract(
            goal="Validate paid order policy", acceptance_criteria=("Run paid policy tests",),
            risk_profile="high",
            slo_profile={"verified_execution": {"version": 1, "units": {
                "Run paid policy tests": {"evidence_type": "test"},
            }}},
        ).to_dict(),
        "checkpoint": {"phase": "planned", "next_action": "inspect billing.py", "blockers": [],
                       "affected_paths": ["billing.py"]},
    })
    store_a.save(task, expected_revision="", owner="developer-a", idempotency_key="ups01-task",
                 authorize_write=lambda: True)
    plan = RepoPlanWorkspace(repo_a).create_plan(
        "plan_paid_order_policy", "Paid order policy", default_target_ref="refs/heads/main",
        tasks={"task_review_paid_policy": {"title": "Review intended policy", "work_status": "planned"}},
    )
    assert plan["success"] is True
    finding = quality_report(store_a.catalog())["findings"]
    mismatch = next(item for item in finding if item["type"] == "source_literal_mismatch")
    review = build_finding_review(store_a.catalog(), mismatch["id"], mismatch["subject_digest"],
                                  "confirmed_issue", "Runtime flag contradicts the approved policy.")
    store_a.save(review, expected_revision="", owner="developer-a", idempotency_key="ups01-review",
                 authorize_write=lambda: True)
    task["relations"] = [
        {"type": "implements", "target_kind": "business_rule", "target_id": "rule-paid-reschedule"},
        {"type": "affects", "target_kind": "process", "target_id": "process-paid-orders"},
        {"type": "addresses", "target_kind": "review", "target_id": review["id"]},
    ]
    task_revision = store_a.get("task", task["id"], verify_sources=False)["revision"]
    store_a.save(task, expected_revision=task_revision, owner="developer-a", idempotency_key="ups01-link-task",
                 authorize_write=lambda: True)
    subprocess.run(["git", "-C", str(repo_a), "add", ".local-ai-hub", "policy.md", "billing.py",
                    "test_billing_policy.py"],
                   check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_a), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "publish business state"],
                   check=True, timeout=15)

    repo_b = tmp_path / "developer-b"
    subprocess.run(["git", "clone", "--quiet", str(repo_a), str(repo_b)], check=True, timeout=15)
    store_b = RepoKnowledgeStore(repo_b)
    catalog_b = store_b.catalog()
    assert catalog_b["complete"] is True
    assert {row["record"]["id"] for row in catalog_b["records"]} >= {
        "process-paid-orders", "rule-paid-reschedule", "review-" + mismatch["id"],
    }
    task_b = next(row for row in list_project_tasks(repo_b) if row["id"] == "task-paid-order-reschedule")
    assert { (ref["type"], ref["target_kind"], ref["target_id"]) for ref in task_b["relations"] } == {
        ("implements", "business_rule", "rule-paid-reschedule"),
        ("affects", "process", "process-paid-orders"),
        ("addresses", "review", "review-" + mismatch["id"]),
    }
    decisions_b = {row["id"]: row for row in list_project_memory(repo_b)}
    assert decisions_b["decision-paid-reschedule"]["payload"]["value"] == \
        "Paid orders must retain their payment state."
    rule_b = store_b.get("business_rule", "rule-paid-reschedule")
    assert rule_b["freshness"] == "matching_sources"
    assert rule_b["source_assertion"]["status"] == "mismatch"
    finding_b = next(item for item in quality_report(catalog_b)["findings"] if item["id"] == mismatch["id"])
    assert finding_b["subject_digest"] == mismatch["subject_digest"]
    assert finding_b["review_disposition"] == "confirmed_issue"
    assert RepoPlanWorkspace(repo_b).get_plan("plan_paid_order_policy")["plan"]["tasks"]["task_review_paid_policy"]["work_status"] == "planned"
    failed_test = subprocess.run([sys.executable, "-m", "pytest", "-q", "test_billing_policy.py"],
                                 cwd=repo_b, capture_output=True, text=True, timeout=30)
    assert failed_test.returncode != 0
    (repo_b / "billing.py").write_text("ALLOW_PAID_RESCHEDULE = True\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_b), "add", "billing.py"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_b), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "fix paid order policy"],
                   check=True, timeout=15)
    store_b = RepoKnowledgeStore(repo_b)
    assert not any(item["type"] == "source_literal_mismatch"
                   for item in quality_report(store_b.catalog())["findings"])

    revision = subprocess.run(["git", "-C", str(repo_b), "rev-parse", "HEAD"],
                              check=True, capture_output=True, text=True, timeout=15).stdout.strip()
    state_dir = tmp_path / "developer-b-state"
    state = AgentStateStore(state_dir / "agent_state.sqlite")
    task_store = TaskStore(state)
    task_id = "task-paid-order-reschedule"
    agent_task = task_store.create(
        GoalContract(
            goal="Validate paid order policy",
            acceptance_criteria=("Run paid policy tests",),
            risk_profile="high",
            slo_profile={"verified_execution": {"version": 1, "units": {
                "Run paid policy tests": {"evidence_type": "test"},
            }}},
        ),
        ScopeContext(task_id=task_id),
        task_id=task_id,
        repo_root=str(repo_b),
        repository_revision=revision,
    )
    task_store.claim(task_id, "developer-b", actor="developer-b")
    artifacts = ArtifactStore(state_dir)
    verifier = VerificationStore(state, task_store=task_store, artifact_store=artifacts)
    broker = CommandBroker(
        {"server": {"state_dir": str(state_dir)}, "commands": {"enabled": True}}, artifacts=artifacts,
    )
    broker.set_task_store(task_store)
    broker.set_verification_store(verifier)
    verifier.set_command_execution_record_lookup(broker.get_command_execution_record)
    passed_test = broker.run(
        subprocess.list2cmdline([
            sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
            "test_billing_policy.py",
        ]), str(repo_b), task_id=task_id, criterion="Run paid policy tests",
        timeout=30, bypass_cache=True,
    )
    assert passed_test["success"] is True, passed_test
    receipt = passed_test["verification_receipt"]
    assert broker.get_command_execution_record(
        receipt["command_id"], task_id=task_id, repository_root=str(repo_b),
    ) is not None
    completion = verifier.completion(
        task_id, current_revision=receipt["repository_revision"], current_mutation_generation=0,
    )
    assert completion.complete, completion
    agent_task = task_store.get(task_id, repo_root=str(repo_b))
    assert agent_task is not None
    assert agent_task.verification_receipts["Run paid policy tests"] == receipt["receipt_id"]
    handoff_task = {
        "task_id": agent_task.task_id, "repo_root": str(repo_b),
        "status": agent_task.status.value, "contract": agent_task.contract.to_dict(),
        "checkpoint": agent_task.checkpoint.to_dict(),
        "verification_receipts": dict(agent_task.verification_receipts),
    }
    handoff = attach_historical_verification(
        build_task_handoff(store_b, handoff_task), handoff_task,
        [receipt],
    )
    handoff = attach_source_dependencies(store_b, handoff)
    assert handoff["payload"]["historical_verification"][0]["reported_pass"] is True
    assert handoff["payload"]["source_dependencies"][0]["path"] == "billing.py"
    resumed = handoff_resume_contract(handoff)
    assert "none are valid verification" in resumed["description"]
    assert "verification_receipts" not in resumed
    store_b.save(handoff, expected_revision="", owner="developer-b", idempotency_key="ups05-handoff",
                 authorize_write=lambda: True)
    task_item = store_b.get("task", task_id, verify_sources=False)
    linked_task = task_item["record"]
    linked_task["relations"].append({
        "type": "verification_handoff", "target_kind": "handoff", "target_id": handoff["id"],
    })
    store_b.save(linked_task, expected_revision=task_item["revision"], owner="developer-b",
                 idempotency_key="ups05-link-verification", authorize_write=lambda: True)
    subprocess.run(["git", "-C", str(repo_b), "add", ".local-ai-hub"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_b), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "publish verified handoff"],
                   check=True, timeout=15)
    repo_c = tmp_path / "developer-c"
    subprocess.run(["git", "clone", "--quiet", str(repo_b), str(repo_c)], check=True, timeout=15)
    received_handoff = RepoKnowledgeStore(repo_c).get("handoff", handoff["id"])["record"]
    received_task = RepoKnowledgeStore(repo_c).get("task", task_id)["record"]
    assert received_handoff["payload"]["historical_verification"] == handoff["payload"]["historical_verification"]
    assert received_handoff["payload"]["source_dependencies"] == handoff["payload"]["source_dependencies"]
    assert receipt["receipt_id"] not in json.dumps(received_handoff)
    assert receipt["evidence_id"] not in json.dumps(received_handoff)
    assert {("verification_handoff", handoff["id"])} <= {
        (relation["type"], relation["target_id"]) for relation in received_task["relations"]
    }

    assert not any(item["type"] == "source_literal_mismatch"
                   for item in quality_report(store_b.catalog())["findings"])

    state_b = tmp_path / "developer-b-state"
    projection = rebuild_agent_state_projection(repo_b, state_b)
    assert projection["success"] is True
    assert projection["rebuilt"]["tasks"] == 1
    assert list_project_tasks(repo_b)[0]["id"] == "task-paid-order-reschedule"


def test_e2e_ups_05_repository_consumers_publish_and_rebuild_approved_memory_and_incidents(tmp_path: Path):
    from local_ai_hub.agent_context import ContextCompiler, ContextRequest, _canonical_project_memory_records
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_identity import AgentScope
    from local_ai_hub.agent_incidents import IncidentStore, ToolOutcome
    from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus, MemoryStore
    from local_ai_hub.repo_project_memory import list_project_memory
    from local_ai_hub.repo_project_incidents import list_project_incidents

    repo_a = tmp_path / "developer-a"
    (repo_a / ".local-ai-hub").mkdir(parents=True)
    (repo_a / ".local-ai-hub/.gitignore").write_text("local/\n", encoding="utf-8")
    project_id = "a84239b1-2ae0-4fd7-a10a-d57bca76f8de"
    (repo_a / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    (repo_a / "billing.py").write_text("PAYMENT_STATE_REQUIRED = True\n", encoding="utf-8")
    subprocess.run(["git", "init", "-b", "main", str(repo_a)], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_a), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_a), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                   check=True, timeout=15)

    store_a = RepoKnowledgeStore(repo_a)
    task_id = "approve-payment-invariant"
    task = build_project_task_record(store_a, {
        "task_id": task_id, "status": "planned",
        "contract": {"goal": "Preserve payment state", "acceptance_criteria": ["Payment state remains set"],
                     "non_goals": [], "constraints": [], "risk_profile": "high"},
        "checkpoint": {"phase": "planned", "next_action": "review billing rule", "blockers": [],
                       "affected_paths": ["billing.py"]},
    })
    store_a.save(task, expected_revision="", owner="developer-a", idempotency_key="ups05-task",
                 authorize_write=lambda: True)
    state_a = AgentStateStore(tmp_path / "developer-a-state" / "agent_state.sqlite")
    memories_a = MemoryStore(state_a)
    approved = MemoryRecord.create(
        kind=MemoryKind.DECISION, scope=AgentScope.TASK, scope_id=task_id,
        key="billing.payment_state", value="Paid orders retain their payment state.",
        status=MemoryStatus.CONFIRMED, source="human", evidence_ids=("billing.py",),
        provenance={"root": str(repo_a), "repository_id": project_id},
    )
    memories_a.record(approved, actor="human", idempotency_key="ups05-approved-payment-rule")
    memories_a.record(approved, actor="human", idempotency_key="ups05-approved-payment-rule")
    negative = MemoryRecord.create(
        kind=MemoryKind.GOTCHA, scope=AgentScope.TASK, scope_id=task_id,
        key="billing.payment_retry", value="Do not retry payment mutation after an unknown outcome.",
        status=MemoryStatus.CONFIRMED, source="human", evidence_ids=("billing.py",),
        provenance={"root": str(repo_a), "repository_id": project_id},
    )
    memories_a.record(negative, actor="human", idempotency_key="ups05-payment-negative-knowledge")
    memories_a.record(negative, actor="human", idempotency_key="ups05-payment-negative-knowledge")
    assert len(list_project_memory(repo_a)) == 2

    incidents_a = IncidentStore(state_a)
    captured = incidents_a.capture(ToolOutcome(
        tool_name="command", command="python -m pytest test_billing_policy.py",
        error="payment state invariant failed", exit_code=1, state_revision="rev-payment-1",
        affected_paths=("billing.py",), repository_root=str(repo_a),
    ))
    assert captured is not None
    assert len(list_project_incidents(repo_a)) == 1
    subprocess.run(["git", "-C", str(repo_a), "add", ".local-ai-hub"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_a), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "publish approved knowledge"],
                   check=True, timeout=15)

    repo_b = tmp_path / "developer-b"
    subprocess.run(["git", "clone", "--quiet", str(repo_a), str(repo_b)], check=True, timeout=15)
    state_b_path = tmp_path / "developer-b-state" / "agent_state.sqlite"
    canonical_records = list_project_memory(repo_b)
    canonical_payment = next(
        item for item in canonical_records
        if item["payload"]["key"] == "billing.payment_state"
    )
    disabled_projection = MemoryStore(AgentStateStore(state_b_path, enabled=False))
    payment_query = {"root": str(repo_b), "repository_id": project_id, "task_id": task_id}
    assert not state_b_path.exists()
    payment_records = disabled_projection.find(key="billing.payment_state", semantic=False, **payment_query)
    assert [(record.record_id, record.value) for record in payment_records] == [
        (canonical_payment["id"], approved.value),
    ]
    assert disabled_projection.get(
        canonical_payment["id"], **payment_query,
    ) is not None
    assert disabled_projection.get(
        canonical_payment["id"], branch="main", **payment_query,
    ) is None
    assert not state_b_path.exists()

    projection = rebuild_agent_state_projection(repo_b, state_b_path.parent)
    assert projection["success"] is True
    assert projection["rebuilt"]["memory"] == 2
    state_b = AgentStateStore(state_b_path)
    projected_memory = MemoryStore(state_b)
    assert projected_memory.find(key="billing.payment_state", semantic=False, **payment_query) == payment_records
    assert projected_memory.delete(
        canonical_payment["id"], scope=AgentScope.TASK, scope_id=task_id,
        root=str(repo_b), repository_id=project_id, task_id=task_id,
    ) is False
    assert any(item["id"] == canonical_payment["id"] for item in list_project_memory(repo_b))
    projected_memory.quarantine(
        canonical_payment["id"], "Payment policy needs review", actor="human",
        root=str(repo_b), task_id=task_id,
    )
    unreviewed_retry = MemoryRecord.create(
        kind=MemoryKind.DECISION, scope=AgentScope.TASK, scope_id=task_id,
        key="billing.payment_state", value="Paid orders retain their payment state.",
        status=MemoryStatus.CONFIRMED, source="human", evidence_ids=("billing.py",),
        provenance={"root": str(repo_b), "repository_id": project_id},
    )
    with pytest.raises(ValueError, match="canonical memory record already exists"):
        projected_memory.record(
            unreviewed_retry, actor="human", idempotency_key="ups05-approved-payment-rule",
        )
    assert next(
        item for item in list_project_memory(repo_b)
        if item["id"] == canonical_payment["id"]
    )["payload"]["quarantine_reason"] == "Payment policy needs review"
    with pytest.raises(ValueError, match="must retain its canonical task or branch scope"):
        projected_memory.promote(
            canonical_payment["id"], AgentScope.SESSION, approver="human",
            root=str(repo_b), task_id=task_id,
        )
    state_c = tmp_path / "developer-c-state"
    rebuilt = rebuild_agent_state_projection(repo_b, state_c)
    assert rebuilt["success"] is True
    rebuilt_record = MemoryStore(AgentStateStore(state_c / "agent_state.sqlite")).get(
        canonical_payment["id"], root=str(repo_b), task_id=task_id,
    )
    assert rebuilt_record is not None
    assert rebuilt_record.status is MemoryStatus.QUARANTINED
    assert rebuilt_record.quarantine_reason == "Payment policy needs review"
    promoted_record = MemoryStore(AgentStateStore(state_c / "agent_state.sqlite")).promote(
        canonical_payment["id"], AgentScope.TASK, approver="human",
        root=str(repo_b), task_id=task_id,
    )
    assert promoted_record.status is MemoryStatus.CONFIRMED
    assert "quarantine_reason" not in next(
        item for item in list_project_memory(repo_b)
        if item["id"] == canonical_payment["id"]
    )["payload"]
    memories_c = MemoryStore(AgentStateStore(state_c / "agent_state.sqlite"))
    memories_c.quarantine(
        canonical_payment["id"], "Payment policy needs review", actor="human",
        root=str(repo_b), task_id=task_id,
    )
    memories_c.promote(
        canonical_payment["id"], AgentScope.TASK, approver="human",
        root=str(repo_b), task_id=task_id,
    )
    canonical_memory = _canonical_project_memory_records(ContextRequest(
        root=str(repo_b), repository_id=project_id, coordination_id=project_id, task_id=task_id,
        include_kinds=("decision", "negative_knowledge"),
    ))
    assert {record.key for record in canonical_memory} == {"billing.payment_state", "billing.payment_retry"}
    context = ContextCompiler(state_b, memory_store=projected_memory).compile(ContextRequest(
        root=str(repo_b), repository_id=project_id, coordination_id=project_id, task_id=task_id,
    ))
    memory_content = {item.element_id: item.content for item in context.elements}
    assert any("Paid orders retain their payment state." in content for content in memory_content.values())
    assert any("Do not retry payment mutation after an unknown outcome." in content
               for content in memory_content.values()), (memory_content, context.warnings)
    incidents_b = IncidentStore(state_b).list_incidents(root=str(repo_b))
    assert len(incidents_b) == 1
    assert incidents_b[0].fingerprint.signature_hash == captured.fingerprint.signature_hash
    (repo_b / "billing.py").write_text("PAYMENT_STATE_REQUIRED = False\n", encoding="utf-8")
    assert MemoryStore(AgentStateStore(state_c / "agent_state.sqlite")).get(
        canonical_payment["id"], root=str(repo_b), repository_id=project_id, task_id=task_id,
    ) is None


def test_e2e_ups_13_offline_clones_publish_and_later_detect_competing_attempts(tmp_path: Path):
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_task_models import GoalContract, TaskStatus
    from local_ai_hub.repo_task_handoff import build_task_handoff, attach_source_dependencies
    from local_ai_hub.repo_knowledge_management import manage_repository_knowledge

    project_id = "a9e5e924-e17d-4a62-aac1-7c7918367fe1"
    repo_a = tmp_path / "origin"
    (repo_a / ".local-ai-hub").mkdir(parents=True)
    (repo_a / ".local-ai-hub/.gitignore").write_text("local/\n", encoding="utf-8")
    (repo_a / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    (repo_a / "billing.py").write_text("PAID_ORDER = True\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", "-b", "main", str(repo_a)], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_a), "add", ".local-ai-hub", "billing.py"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_a), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                   check=True, timeout=15)
    store_a = RepoKnowledgeStore(repo_a)
    parent = build_project_task_record(store_a, {
        "task_id": "task-parent", "status": "planned",
        "contract": GoalContract(
            goal="Check paid order policy", acceptance_criteria=("Preserve paid orders",),
            risk_profile="high",
            slo_profile={"verified_execution": {"version": 1, "units": {
                "Preserve paid orders": {"evidence_type": "source_review"},
            }}},
        ).to_dict(),
        "checkpoint": {"phase": "planned", "next_action": "inspect policy", "blockers": [],
                       "affected_paths": ["billing.py"]},
    })
    store_a.save(parent, expected_revision="", owner="origin", idempotency_key="ups13-parent",
                 authorize_write=lambda: True)
    handoff = attach_source_dependencies(store_a, build_task_handoff(store_a, {
        "task_id": "task-parent", "repo_root": str(repo_a), "status": "blocked",
        "contract": GoalContract.from_dict(parent["payload"]["contract"]).to_dict(),
        "checkpoint": {"affected_paths": ["billing.py"]},
    }))
    store_a.save(handoff, expected_revision="", owner="origin", idempotency_key="ups13-handoff",
                 authorize_write=lambda: True)
    subprocess.run(["git", "-C", str(repo_a), "add", ".local-ai-hub"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_a), "add", "billing.py"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_a), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "publish task"],
                   check=True, timeout=15)

    clone_b, clone_c = tmp_path / "developer-b", tmp_path / "developer-c"
    for clone in (clone_b, clone_c):
        subprocess.run(["git", "clone", "--quiet", "--branch", "main", str(repo_a), str(clone)],
                       check=True, timeout=15)
        store = RepoKnowledgeStore(clone)
        handoff_on_clone = store.get("handoff", handoff["id"], verify_sources=False)
        preview = manage_repository_knowledge({}, {
            "root": str(clone), "action": "preview_handoff_resume", "handoff_id": handoff["id"],
            "expected_revision": handoff_on_clone["revision"],
        }, authorize_operator_write=lambda: False)
        assert preview["resume_allowed"] is True, preview
        attempt_id = "attempt-" + clone.name[-1]
        local_state_dir = tmp_path / f"{clone.name}-private-state"
        local_tasks = TaskStore(AgentStateStore(local_state_dir / "agent_state.sqlite"))
        local_attempt = local_tasks.create(
            GoalContract.from_dict(preview["contract"]),
            ScopeContext(repository_id=project_id, task_id=attempt_id),
            task_id=attempt_id, actor=clone.name, repo_root=str(clone),
            _handoff_resume={"handoff_id": handoff["id"], "revision": preview["revision"],
                             "preview_digest": preview["preview_digest"]},
        )
        claimed = local_tasks.claim(attempt_id, clone.name, actor=clone.name)
        active = local_tasks.transition(
            attempt_id, TaskStatus.ACTIVE, reason="start offline attempt", actor=clone.name,
            idempotency_key=f"ups13-start-{attempt_id}",
        )
        assert claimed.owner == clone.name and active.owner == clone.name
        assert active.status is TaskStatus.ACTIVE
        assert local_attempt.task_id == attempt_id
        subprocess.run(["git", "-C", str(clone), "add", ".local-ai-hub"], check=True, timeout=15)
        subprocess.run(["git", "-C", str(clone), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "start offline attempt"],
                       check=True, timeout=15)

    subprocess.run(["git", "-C", str(clone_b), "remote", "add", "developer-c", str(clone_c)],
                   check=True, timeout=15)
    subprocess.run(["git", "-C", str(clone_b), "fetch", "--quiet", "developer-c", "main"],
                   check=True, timeout=15)
    subprocess.run(["git", "-C", str(clone_b), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "merge", "--quiet", "--no-edit", "FETCH_HEAD"],
                   check=True, timeout=15)
    state_dir = tmp_path / "developer-b-state"
    assert rebuild_agent_state_projection(clone_b, state_dir)["success"] is True
    projected_tasks = TaskStore(AgentStateStore(state_dir / "agent_state.sqlite")).list_tasks(
        repo_root=str(clone_b)
    ).tasks
    assert {item.task_id for item in projected_tasks} >= {"attempt-b", "attempt-c"}
    for item in projected_tasks:
        if item.task_id in {"attempt-b", "attempt-c"}:
            assert item.checkpoint.state_data["_agent_task_lineage"]["competing_attempt_ids"] == [
                "attempt-b", "attempt-c",
            ]
    assert TaskStore(AgentStateStore(state_dir / "agent_state.sqlite")).get(
        "attempt-c", repo_root=str(clone_b)
    ).lease_id == ""
