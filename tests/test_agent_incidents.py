from __future__ import annotations

from pathlib import Path
from contextlib import closing
import sqlite3
import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.sqlite_support import DurableSchemaMismatchError
import local_ai_hub.agent_incidents as agent_incidents_module
from local_ai_hub.agent_incidents import (
    IncidentFingerprint,
    IncidentStore,
    ToolOutcome,
)


@pytest.fixture
def store(tmp_path: Path) -> IncidentStore:
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    return IncidentStore(state_store)



def test_incident_store_rejects_incomplete_table_without_losing_rows(tmp_path: Path):
    db_path = tmp_path / "agent_state.sqlite3"
    state_store = AgentStateStore(db_path)
    state_store._ensure_schema()
    with closing(sqlite3.connect(db_path)) as con:
        con.execute("CREATE TABLE agent_incidents (incident_id TEXT PRIMARY KEY, operation_class TEXT NOT NULL, preserved_note TEXT)")
        con.execute("INSERT INTO agent_incidents(incident_id, operation_class, preserved_note) VALUES('legacy-1', 'command', 'keep me')")
        con.commit()

    with pytest.raises(DurableSchemaMismatchError):
        IncidentStore(state_store)
    with closing(sqlite3.connect(db_path)) as con:
        columns = {str(row[1]) for row in con.execute("PRAGMA table_info(agent_incidents)")}
        row = con.execute(
            "SELECT incident_id, operation_class, preserved_note FROM agent_incidents"
        ).fetchone()
    assert columns == {"incident_id", "operation_class", "preserved_note"}
    assert row == ("legacy-1", "command", "keep me")


def test_incident_schema_initialization_uses_bounded_transaction(tmp_path: Path, monkeypatch):
    observed = []
    original_transaction = agent_incidents_module.write_transaction

    def record_transaction(connection, **kwargs):
        observed.append(kwargs)
        return original_transaction(connection, **kwargs)

    monkeypatch.setattr(agent_incidents_module, "write_transaction", record_transaction)
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    IncidentStore(state_store)

    assert observed == [
        {
            "max_duration_seconds": 5.0,
            "rollback_label": "agent incident schema initialization",
        }
    ]
def failed_command_outcome(
    error: str, revision: str = "rev-1", *, root: str = ""
) -> ToolOutcome:
    return ToolOutcome(
        tool_name="command",
        command="python -m pytest",
        error=error,
        exit_code=1,
        state_revision=revision,
        evidence_ids=("ev-fail-1",),
        repository_root=root,
    )


def test_same_error_signature_reuses_verified_fix_after_state_match(store: IncidentStore, tmp_path: Path):
    import json
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_project_incidents import build_project_incident_record

    root_path = tmp_path / "repo"
    (root_path / ".local-ai-hub" / "agent-os" / "incidents").mkdir(parents=True)
    (root_path / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    root = str(root_path)
    fingerprint = IncidentFingerprint("OperationalError", "command", "a1b2c3d4e5f60718")
    record = build_project_incident_record(RepoKnowledgeStore(root_path), {
        "incident_id": "inc-verified-fix", **fingerprint.to_dict(), "state_revision": "rev-1",
        "resolved": True, "verified_fix": "retry after busy backoff", "confidence": 0.95,
    })
    (root_path / ".local-ai-hub" / "agent-os" / "incidents" / "inc-verified-fix.json").write_text(
        json.dumps(record), encoding="utf-8",
    )
    decision = store.retry_decision(fingerprint, "rev-1", root=root)
    assert decision.action == "apply_verified_fix"
    assert decision.verified_fix == "retry after busy backoff"


def test_negative_knowledge_stops_repeat_until_state_changes(store: IncidentStore, tmp_path: Path):
    import json
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_project_incidents import build_project_incident_record

    root_path = tmp_path / "repo"
    (root_path / ".local-ai-hub" / "agent-os" / "incidents").mkdir(parents=True)
    (root_path / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    root = str(root_path)
    fingerprint = IncidentFingerprint("RuntimeError", "command", "a1b2c3d4e5f60718")
    record = build_project_incident_record(RepoKnowledgeStore(root_path), {
        "incident_id": "inc-unresolved", **fingerprint.to_dict(), "state_revision": "rev-1",
        "resolved": False, "redacted_message": "invalid config",
    })
    (root_path / ".local-ai-hub" / "agent-os" / "incidents" / "inc-unresolved.json").write_text(
        json.dumps(record), encoding="utf-8",
    )
    decision1 = store.retry_decision(fingerprint, "rev-1", root=root)
    assert decision1.action == "stop"

    decision2 = store.retry_decision(fingerprint, "changed_rev", root=root)
    assert decision2.action == "retry"


def test_retry_decision_ignores_unpublished_local_incidents(store: IncidentStore, tmp_path: Path):
    fingerprint = IncidentFingerprint("runtime", "command", "missing")
    repo = tmp_path / "repo"
    repo.mkdir()
    root = str(repo)
    other = tmp_path / "other"
    other.mkdir()
    incident = store.capture(failed_command_outcome("same command failed", root=root))
    assert incident is not None
    assert store.retry_decision(incident.fingerprint, "rev-1", root=root).action == "proceed"
    assert store.retry_decision(incident.fingerprint, "rev-1", root=str(other)).action == "proceed"
    with pytest.raises(TypeError, match="root"):
        store.retry_decision(fingerprint, "rev")
    with pytest.raises(ValueError, match="root"):
        store.retry_decision(fingerprint, "rev", root="")
    with pytest.raises(TypeError):
        store.retry_decision(fingerprint, "rev", tenant="retired-label")


def test_capture_publishes_shared_project_incident_before_local_projection(
    store: IncidentStore, tmp_path: Path,
):
    import json
    from local_ai_hub.repo_project_incidents import list_project_incidents

    root = tmp_path / "repo"
    (root / ".local-ai-hub" / "agent-os").mkdir(parents=True)
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")

    incident = store.capture(failed_command_outcome("database is unavailable", root=str(root)))
    second_agent = IncidentStore(AgentStateStore(tmp_path / "other-state" / "agent_state.sqlite"))
    repeated = second_agent.capture(failed_command_outcome("database is unavailable", root=str(root)))
    metadata_root = second_agent.capture(ToolOutcome(
        tool_name="command", command="python -m pytest", error="database is unavailable",
        exit_code=1, state_revision="rev-2", metadata={"repository_root": str(root)},
    ))

    assert incident is not None
    assert repeated is not None and repeated.incident_id == incident.incident_id
    assert repeated.created_at == incident.created_at
    assert metadata_root is not None and metadata_root.incident_id == incident.incident_id
    published = list_project_incidents(root)
    assert len(published) == 1
    assert published[0]["payload"]["signature_hash"] == incident.fingerprint.signature_hash
    assert published[0]["payload"]["state_revision"] == "rev-2"
    project_store = IncidentStore(AgentStateStore(tmp_path / "project-state" / "agent_state.sqlite"))
    project_view = project_store.list_incidents(root=str(root))
    assert len(project_view) == 1 and project_view[0].state_revision == "rev-2"
    assert store.retry_decision(incident.fingerprint, "rev-2", root=str(root)).action == "stop"
    store.resolve(
        incident.incident_id, verified_fix="Added a bounded retry after SQLite busy errors",
        root=str(root),
    )
    published = list_project_incidents(root)
    assert published[0]["payload"]["resolved"] is True
    assert published[0]["payload"]["verified_fix"] == "Added a bounded retry after SQLite busy errors"


<<<<<<< HEAD
=======
def test_resolve_refreshes_stale_project_incident_before_publishing(
    store: IncidentStore, tmp_path: Path,
):
    import json
    from local_ai_hub.repo_project_incidents import list_project_incidents

    root = tmp_path / "repo"
    (root / ".local-ai-hub" / "agent-os").mkdir(parents=True)
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    incident = store.capture(failed_command_outcome("database is unavailable", root=str(root)))
    assert incident is not None

    stale_store = IncidentStore(AgentStateStore(tmp_path / "stale-state" / "agent_state.sqlite"))
    stale_incident = stale_store.list_incidents(root=str(root))[0]
    stale_capture_store = IncidentStore(AgentStateStore(tmp_path / "stale-capture-state" / "agent_state.sqlite"))
    stale_capture_store.list_incidents(root=str(root))
    store.resolve(
        incident.incident_id,
        verified_fix="Restored the database connection pool",
        root_cause="Pool shutdown raced with an active request",
        root=str(root),
    )

    reopened = stale_capture_store.capture(failed_command_outcome("database is unavailable", root=str(root)))
    assert reopened is not None and reopened.resolved is False
    assert reopened.root_cause == "Pool shutdown raced with an active request"

    resolved = stale_store.resolve(
        stale_incident.incident_id,
        verified_fix="Added connection pool shutdown synchronization",
        root=str(root),
    )

    assert resolved.root_cause == "Pool shutdown raced with an active request"
    assert list_project_incidents(root)[0]["payload"]["root_cause"] == resolved.root_cause


>>>>>>> codex/pr9-v4-final-publish-20261130
def test_ignored_incident_publishes_and_rebuilds_across_checkouts(
    store: IncidentStore, tmp_path: Path,
):
    import json
    from local_ai_hub.repo_project_incidents import list_project_incidents

    root = tmp_path / "repo"
    (root / ".local-ai-hub" / "agent-os").mkdir(parents=True)
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    incident = store.capture(failed_command_outcome("known flaky failure", root=str(root)))
    assert incident is not None

    ignored = store.set_ignored(incident.incident_id, root=str(root))
    assert ignored.ignored is True
    assert list_project_incidents(root)[0]["payload"]["ignored"] is True
    assert store.retry_decision(incident.fingerprint, incident.state_revision, root=str(root)).action == "proceed"

    second = IncidentStore(AgentStateStore(tmp_path / "clone-state" / "agent_state.sqlite"))
    assert second.list_incidents(root=str(root))[0].ignored is True


def test_expired_canonical_incident_does_not_block_retry(store: IncidentStore, tmp_path: Path):
    import json
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_project_incidents import build_project_incident_record

    root = tmp_path / "repo"
    incident_dir = root / ".local-ai-hub" / "agent-os" / "incidents"
    incident_dir.mkdir(parents=True)
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    fingerprint = IncidentFingerprint("RuntimeError", "command", "deadbeef12345678")
    record = build_project_incident_record(RepoKnowledgeStore(root), {
        "incident_id": "inc-expired",
        **fingerprint.to_dict(),
        "resolved": False,
        "state_revision": "same-revision",
        "expires_at": 1,
    })
    (incident_dir / "inc-expired.json").write_text(json.dumps(record), encoding="utf-8")

    assert store.retry_decision(fingerprint, "same-revision", root=str(root)).action == "proceed"


@pytest.mark.parametrize("tool_name", ["test", "test_runner", "test_tool"])
def test_capture_normalizes_unknown_operation_classes_for_shared_projects(
    store: IncidentStore, tmp_path: Path, tool_name: str,
):
    import json
    from local_ai_hub.repo_project_incidents import list_project_incidents

    root = tmp_path / "repo"
    control = root / ".local-ai-hub"
    control.mkdir(parents=True)
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")

    outcome = ToolOutcome(
        tool_name=tool_name, command="python -m pytest", error="fixture worker failure",
        exit_code=1, state_revision="rev-1", repository_root=str(root),
    )
    incident = store.capture(outcome)
    repeated = store.capture(outcome)

    assert incident is not None and incident.operation_class == "tool"
    assert repeated is not None and repeated.incident_id == incident.incident_id and repeated.attempts == 2
    published = list_project_incidents(root)
    assert len(published) == 1
    assert published[0]["payload"]["operation_class"] == "tool"
    assert store.retry_decision(incident.fingerprint, incident.state_revision, root=str(root)).action == "stop"


def test_capture_does_not_fallback_to_sqlite_for_non_shared_git_projects(
    store: IncidentStore, tmp_path: Path,
):
    import json

    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "read_only",
    }), encoding="utf-8")

    with pytest.raises(ValueError, match="shared Git-backed"):
        store.capture(failed_command_outcome("permission denied", root=str(root)))
    assert store.list_incidents() == []


def test_retry_decision_stops_on_conflicting_published_incidents(store: IncidentStore, tmp_path: Path):
    import json
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_project_incidents import build_project_incident_record

    repo = tmp_path / "repo"
    incidents = repo / ".local-ai-hub" / "agent-os" / "incidents"
    incidents.mkdir(parents=True)
    (repo / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    fingerprint = IncidentFingerprint("RuntimeError", "command", "a1b2c3d4e5f60718")
    data = {
        "operation_class": fingerprint.operation_class,
        "error_class": fingerprint.error_class,
        "signature_hash": fingerprint.signature_hash,
        "state_revision": "rev-1",
    }
    store_repo = RepoKnowledgeStore(repo)
    records = (
        build_project_incident_record(store_repo, {"incident_id": "inc-unresolved", **data, "resolved": False}),
        build_project_incident_record(store_repo, {
            "incident_id": "inc-resolved", **data, "resolved": True, "verified_fix": "Apply safe fix",
        }),
    )
    for record in records:
        (incidents / f"{record['id']}.json").write_text(json.dumps(record), encoding="utf-8")

    decision = store.retry_decision(fingerprint, "rev-1", root=str(repo))
    assert decision.action == "stop"
    assert "conflicting canonical incidents" in decision.reason


def test_policy_blocks_and_cancellations_do_not_produce_incidents(store: IncidentStore):
    blocked = ToolOutcome(
        tool_name="command",
        error="command blocked: not in allowlist",
        policy_blocked=True,
    )
    assert store.capture(blocked) is None

    cancelled = ToolOutcome(
        tool_name="command",
        cancelled=True,
    )
    assert store.capture(cancelled) is None


def test_incident_store_resolve_all(store: IncidentStore):
    inc1 = store.capture(failed_command_outcome("syntax error", revision="rev-1"))
    inc2 = store.capture(failed_command_outcome("import error", revision="rev-1"))
    assert inc1 is not None and inc2 is not None

    count = store.resolve_all()
    assert count >= 2
    active = store.list_incidents(resolved=False)
    assert len(active) == 0
    resolved = store.list_incidents(resolved=True)
    assert len(resolved) >= 2


def test_resolve_all_does_not_promote_unverified_fix(store: IncidentStore):
    incident = store.capture(ToolOutcome(
        tool_name="command",
        command="python -m pytest",
        error="temporary database failure",
        exit_code=1,
        metadata={"verified_fix": "retry after clearing the database"},
    ))
    assert incident is not None and not incident.has_verified_fix()

    assert store.resolve_all() == 1

    resolved = store.get(incident.incident_id)
    assert resolved is not None and resolved.is_resolved()
    assert not resolved.has_verified_fix()
    assert resolved.to_dict()["verified_fix"] is None


@pytest.mark.parametrize("verified_fix", [
    "resolved", "Resolved by operator", "Manual fix applied",
    "Operator cleared unresolved incidents",
])
def test_incident_store_rejects_vague_verified_fix(store: IncidentStore, verified_fix: str):
    incident = store.capture(failed_command_outcome("database unavailable"))
    assert incident is not None

    with pytest.raises(ValueError, match="concrete verified fix"):
        store.resolve(incident.incident_id, verified_fix=verified_fix)


def test_summary_count_matches_grouped_incident_listing(store: IncidentStore, tmp_path: Path):
    root_a = str(tmp_path / "repo-a")
    root_b = str(tmp_path / "repo-b")
    store.capture(failed_command_outcome("same failure", root=root_a))
    store.capture(failed_command_outcome("same failure", root=root_a))
    store.capture(failed_command_outcome("same failure", root=root_b))

    assert len(store.list_incidents()) == 2
    assert store.summary_count() == 2

