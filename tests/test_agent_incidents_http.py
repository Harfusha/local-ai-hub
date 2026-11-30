from __future__ import annotations

from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_incidents import IncidentStore, ToolOutcome
from local_ai_hub import http_post_agent_state
from local_ai_hub.sqlite_support import connect_sqlite


def _post_incident(monkeypatch, tmp_path, record):
    root = str(tmp_path.resolve())
    store = IncidentStore(AgentStateStore(tmp_path / "incidents.sqlite3"))
    app = SimpleNamespace(
        agent_incidents=store,
        config={"security": {"allowed_roots": [root]}},
    )
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    monkeypatch.setattr(http_server, "detailed_diagnostics_enabled", lambda *_args, **_kwargs: True)
    handler = object.__new__(http_server.Handler)
    handler.path = "/api/agent-state/incidents"
    handler.command = "POST"
    handler.headers = {"Content-Type": "application/json"}
    handler._require_authorized = lambda *_args, **_kwargs: True
    handler._begin_trace = lambda *_args: None
    handler._read_json = lambda: {"action": "record", "root": root, **record}
    responses = []
    handler._send = lambda status, payload, **_kwargs: responses.append((status, payload))
    handler.do_POST()
    assert len(responses) == 1
    return responses[0], store


<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
def test_http_rejects_legacy_incident_record_without_mutating_store(monkeypatch, tmp_path):
    (status, payload), store = _post_incident(monkeypatch, tmp_path, {
        "message": "fixture operation failed",
        "operation_class": "command",
        "root_cause": "worker returned no patch",
    })
    assert status == 403 and payload["success"] is False
    assert "scoped mutation contract" in payload["error"]
    assert store.list_incidents() == []


def test_scoped_incident_list_uses_canonical_project_lookup(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    store = SimpleNamespace(state_store=SimpleNamespace(enabled=True))
    app = SimpleNamespace(agent_incidents=store)
    monkeypatch.setattr(http_server, "APP", app)
    calls = []
    rows = [{"incident_id": "incident-1"}]
    monkeypatch.setattr(http_post_agent_state, "_canonical_project_incidents",
                        lambda actual_root, query, limit: calls.append((actual_root, query, limit)) or rows)
    handler = object.__new__(http_server.Handler)
    responses = []
    handler._send = lambda status, payload: responses.append((status, payload))

    http_post_agent_state.handle_agent_state_incidents(
        handler, {"action": "inventory", "root": root, "limit": 25},
    )

    assert calls == [(root, "", 25)]
    assert responses == [(200, {"success": True, "negative_knowledge": rows, "incidents": rows})]


=======
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-master-publish
def test_resolve_rejects_reserved_placeholder(tmp_path):
    store = IncidentStore(AgentStateStore(tmp_path / "legacy.sqlite3"))
    root = str(tmp_path.resolve())
    incident = store.capture(ToolOutcome(
        tool_name="command", error="fixture worker failure", exit_code=1,
        state_revision="rev-1", repository_root=root,
    ))
    assert incident is not None
    with pytest.raises(ValueError, match="verified_fix must describe a concrete verified fix"):
        store.resolve(incident.incident_id, verified_fix=" ReSoLvEd ", root_cause="worker returned no patch")
    assert store.resolve_all() == 1
    record = store.get(incident.incident_id)
    assert record is not None and record.resolved is True and record.verified_fix is None


def test_capture_rejects_reserved_verified_fix_placeholder(tmp_path):
    store = IncidentStore(AgentStateStore(tmp_path / "incidents.sqlite3"))
    with pytest.raises(ValueError, match="verified_fix must describe a concrete verified fix"):
        store.capture(ToolOutcome(
            tool_name="command", error="failure", exit_code=1, state_revision="rev-1",
            repository_root=str(tmp_path.resolve()), metadata={"verified_fix": "resolved"},
        ))


def test_http_rejects_retired_incident_record_action(monkeypatch, tmp_path):
    (status, payload), store = _post_incident(monkeypatch, tmp_path, {
        "message": "fixture operation failed",
        "operation_class": "command",
        "root_cause": "worker returned no patch",
        "verified_fix": "validated retry on the same fixture",
    })
    assert status == 403
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    assert store.list_incidents() == []
=======
    assert payload["error"] == "incident action requires a scoped mutation contract"
>>>>>>> codex/pr9-v4-snapshot
=======
    assert payload["error"] == "incident action requires a scoped mutation contract"
>>>>>>> codex/pr9-v4-clean-publish
=======
    assert payload["error"] == "incident action requires a scoped mutation contract"
>>>>>>> codex/pr9-v4-completion
=======
    assert payload["error"] == "incident action requires a scoped mutation contract"
>>>>>>> codex/pr9-v4-master-publish
    assert payload["terminal"] is True and payload["retryable"] is False
    assert store.list_incidents(root=str(tmp_path.resolve())) == []


def test_incident_listing_maps_invalid_canonical_inventory_to_client_error(monkeypatch, tmp_path):
    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError

    root = str(tmp_path.resolve())
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        agent_incidents=SimpleNamespace(state_store=SimpleNamespace(enabled=True)),
        config={"security": {"allowed_roots": [root]}},
    ))
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    def invalid_inventory(*_args, **_kwargs):
        raise RepoPlanValidationError("incomplete canonical inventory")

    monkeypatch.setattr("local_ai_hub.http_post_agent_state._canonical_project_incidents", invalid_inventory)
    handler = object.__new__(http_server.Handler)
    handler.path = f"/api/agent-state/incidents?root={root}"
    handler.headers = {}
    handler._reject_identity_fields = lambda *_args: True
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda *_args: None
    responses = []
    handler._send = lambda status, payload, **_kwargs: responses.append((status, payload))

    handler.do_GET()

    assert len(responses) == 1
    status, payload = responses[0]
    assert status == 400
    assert payload["error"] == "incomplete canonical inventory"
    assert payload["terminal"] is True and payload["retryable"] is False


def test_incident_store_rejects_noncanonical_persisted_placeholder(tmp_path):
    database = tmp_path / "incidents.sqlite3"
    initial = IncidentStore(AgentStateStore(database))
    incident = initial.capture(ToolOutcome(
        tool_name="command", error="fixture worker failure", exit_code=1,
        state_revision="rev-1", repository_root=str(tmp_path.resolve()),
    ))
    assert incident is not None
    with closing(connect_sqlite(database)) as con:
        con.execute("UPDATE agent_incidents SET verified_fix=' resolved ', resolved=1 WHERE incident_id=?", (incident.incident_id,))
        con.commit()

    with pytest.raises(RuntimeError, match="retired verified_fix placeholder"):
        IncidentStore(AgentStateStore(database)).get(incident.incident_id)
