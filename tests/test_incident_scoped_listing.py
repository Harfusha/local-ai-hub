"""Repository incident listing must filter before truncating results."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from local_ai_hub import http_server
from local_ai_hub import http_post_agent_state
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_incidents import IncidentStore, ToolOutcome


@pytest.fixture
def incident_rows(tmp_path):
    store = IncidentStore(AgentStateStore(tmp_path / "incidents.sqlite3"))
    (tmp_path / "repo").mkdir()
    (tmp_path / "foreign").mkdir()
    root = str(tmp_path / "repo")
    foreign_root = str(tmp_path / "foreign")
    rows = {}
    for label, repository, resolved, ignored, updated in (
        ("open", root, 0, 0, 10),
        ("fixed", root, 1, 0, 20),
        ("ignored", root, 0, 1, 30),
        ("foreign", foreign_root, 0, 0, 100),
    ):
        row = store.capture(ToolOutcome(
            tool_name="command", command="python -m pytest",
            error=f"RuntimeError: {label} command failed", exit_code=1,
            state_revision="fixture-revision", repository_root=repository,
        ))
        assert row is not None
        with closing(sqlite3.connect(store.state_store.db_path)) as db:
            db.execute(
                "UPDATE agent_incidents SET resolved=?, ignored=?, updated_at=? "
                "WHERE incident_id=?",
                (resolved, ignored, updated, row.incident_id),
            )
            db.commit()
        rows[label] = row.incident_id
    return store, root, foreign_root, rows


def test_repository_filter_precedes_limit_and_global_listing_is_preserved(incident_rows):
    store, root, _, rows = incident_rows
    assert [r.incident_id for r in store.list_incidents(limit=1)] == [rows["foreign"]]
    assert [r.incident_id for r in store.list_incidents(root=root, limit=1)] == [rows["ignored"]]
    with pytest.raises(FileNotFoundError):
        store.list_incidents(root=root + "-missing", limit=1)


@pytest.mark.parametrize("status,label", [
    ("unresolved", "open"), ("resolved", "fixed"), ("ignored", "ignored"),
])
def test_repository_listing_retains_status_filters_before_limit(incident_rows, status, label):
    store, root, _, rows = incident_rows
    result = store.list_incidents(root=root, status=status, limit=1)
    assert [r.incident_id for r in result] == [rows[label]]


def test_repository_listing_retains_resolved_filter(incident_rows):
    store, root, _, rows = incident_rows
    result = store.list_incidents(root=root, resolved="false")
    assert {r.incident_id for r in result} == {rows["open"], rows["ignored"]}


@pytest.mark.parametrize("root", ["", " ", 0, False, "repo\x00bad"])
def test_explicit_invalid_repository_never_selects_global_listing(incident_rows, root):
    store, _, _, _ = incident_rows
    with pytest.raises(ValueError, match="root"):
        store.list_incidents(root=root)


def test_negative_knowledge_search_still_rejects_empty_query(incident_rows):
    store, root, _, _ = incident_rows
    with pytest.raises(ValueError, match="query"):
        store.find_negative_knowledge("", root=root)


def _get_incidents(monkeypatch, query, *, incidents=(), allow_root=True):
    agent_incidents = SimpleNamespace(state_store=SimpleNamespace(enabled=True))
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_incidents=agent_incidents))
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_: None)
    roots = []
    def canonical(root, query="", limit=100, *, resolved=None):
        roots.append((root, query, limit))
        rows = [row for row in incidents if resolved is None or row.get("resolved") is resolved]
        return rows[:limit]
    monkeypatch.setattr(
        http_post_agent_state, "_canonical_project_incidents",
        canonical,
    )
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    handler.path = "/api/agent-state/incidents?" + urlencode(query)
    handler._reject_identity_fields = lambda _: True
    handler._require_authorized = lambda *args, **kwargs: True
    handler._begin_trace = lambda _: None
    responses = []
    handler._send = lambda status, payload: responses.append((status, payload))

    def bind_root(values):
        root = values["root"][0]
        if not allow_root:
            handler._send(403, {"success": False, "error": "root is not authorized"})
            return False
        values["root"] = [root]
        return allow_root

    handler._bind_repository_root_query = bind_root
    handler.do_GET()
    assert len(responses) == 1
    return responses[0], roots


def test_scoped_get_uses_canonical_project_listing(monkeypatch, incident_rows):
    _, root, _, _ = incident_rows
    (status, payload), roots = _get_incidents(
        monkeypatch, {"root": root, "resolved": "false", "limit": 1},
        incidents=[
            {"incident_id": "fixed", "resolved": True},
            {"incident_id": "open", "resolved": False},
        ],
    )
    assert status == 200 and payload["success"] is True
    assert [r["incident_id"] for r in payload["incidents"]] == ["open"]
    assert roots == [(root, "", 1)]


def test_canonical_incident_filter_precedes_limit(monkeypatch, tmp_path):
    from local_ai_hub import repo_knowledge, repo_project_incidents

    records = [
        {"id": "fixed", "project_id": "p", "payload": {"resolved": True}},
        {"id": "open", "project_id": "p", "payload": {"resolved": False}},
    ]
    monkeypatch.setattr(repo_project_incidents, "list_project_incidents", lambda _root: records)
    monkeypatch.setattr(repo_knowledge, "RepoKnowledgeStore", lambda *a, **k: SimpleNamespace(
        manifest=lambda: ({"project_id": "p"}, None), get=lambda *a, **k: {},
    ))
    rows = http_post_agent_state._canonical_project_incidents(str(tmp_path), limit=1, resolved=False)
    assert [row["incident_id"] for row in rows] == ["open"]


@pytest.mark.parametrize("limit", ["invalid", "0", "-1", "101"])
def test_get_rejects_invalid_incident_limit_before_read(monkeypatch, tmp_path, limit):
    (status, payload), reads = _get_incidents(monkeypatch, {"root": str(tmp_path), "limit": limit})
    assert status == 400
    assert payload["success"] is False and payload["terminal"] is True
    assert payload["retryable"] is False
    assert reads == []


def test_get_rejects_invalid_resolved_filter_before_read(monkeypatch, tmp_path):
    (status, payload), reads = _get_incidents(monkeypatch, {"root": str(tmp_path), "resolved": "maybe"})
    assert status == 400 and payload["error"] == "resolved must be a boolean"
    assert reads == []


def test_get_requires_root_instead_of_global_incident_listing(monkeypatch, incident_rows):
    (status, payload), roots = _get_incidents(monkeypatch, {"limit": 1})
    assert status == 400 and payload["success"] is False
    assert "requires root" in payload["error"]
    assert roots == []


def test_all_is_scoped_as_a_root_name_not_a_global_alias(monkeypatch):
    (status, payload), roots = _get_incidents(
        monkeypatch, {"root": "all", "limit": 1}, incidents=[{"incident_id": "scoped"}],
    )
    assert status == 200 and payload["success"] is True
    assert [row["incident_id"] for row in payload["incidents"]] == ["scoped"]
    assert roots == [("all", "", 1)]


def test_scoped_get_authorizes_root_before_canonical_read(monkeypatch, incident_rows):
    _, root, _, _ = incident_rows
    def unexpected_read(*args, **kwargs):
        pytest.fail("unauthorized canonical incident read")
    monkeypatch.setattr(http_post_agent_state, "_canonical_project_incidents", unexpected_read)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_incidents=SimpleNamespace(
        state_store=SimpleNamespace(enabled=True),
    )))
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_: None)
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    handler.path = "/api/agent-state/incidents?" + urlencode({"root": root})
    handler._reject_identity_fields = lambda _: True
    handler._require_authorized = lambda *args, **kwargs: True
    handler._begin_trace = lambda _: None
    responses = []
    handler._send = lambda status, payload: responses.append((status, payload))
    handler._bind_repository_root_query = lambda _: handler._send(
        403, {"success": False, "error": "root is not authorized"},
    ) or False
    handler.do_GET()
    assert len(responses) == 1
    status, payload = responses[0]
    assert status == 403 and payload["success"] is False
