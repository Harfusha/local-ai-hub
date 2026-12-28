import json
import sqlite3
import time
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tools.desktop_dispatch_coordination import dispatch_coordination
from tools.desktop_dispatch_observability import registered_operations_request


def test_registered_operations_bridge_preserves_project_partition(monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    from tools import desktop_dispatch_observability as bridge

    paths = []
    monkeypatch.setattr(bridge, "checked_get", lambda _control, path, **_kw: paths.append(path) or {"success": True})
    args = {"kind": "work_orders", "offset": 50, "limit": 50, "scope_offset": 2,
            "scope_end": 5, "registry_revision": "a" * 64, "scope_revision": "b" * 64}
    assert registered_operations_request(object(), args)["success"]
    query = parse_qs(urlsplit(paths[0]).query)
    assert query == {key: [str(value)] for key, value in args.items()}
    with pytest.raises(ValueError):
        registered_operations_request(object(), {**args, "scope_end": 2})


def test_offline_catalog_reads_only_authorized_existing_registry(tmp_path, monkeypatch):
    root = tmp_path / "allowed"
    root.mkdir()
    denied = tmp_path / "denied"
    denied.mkdir()
    plans = root / ".local-ai-hub" / "plans"
    plans.mkdir(parents=True)
    (plans / "plan_a.plan.json").write_text(json.dumps({
        "schema_version": 1, "id": "plan_a", "title": "Local plan",
        "lifecycle": "active", "tasks": {"task_a": {"secret": "PRIVATE"}},
    }), encoding="utf-8")
    state = tmp_path / "state"
    state.mkdir()
    with closing(sqlite3.connect(state / "preprocess.sqlite3")) as con:
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, registered_at REAL)")
        con.executemany("INSERT INTO projects VALUES (?,?)",
                        [(str(root.resolve()), time.time()), (str(denied.resolve()), time.time())])
        con.commit()
    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = {json.dumps(str(state))}\n'
        f'[security]\nallowed_roots = [{json.dumps(str(root))}]\n'
        '[features]\ncoord = true\n', encoding="utf-8",
    )
    client = Mock()
    client._online.return_value = False
    client._readiness_local.connection_refused = True
    control = SimpleNamespace(config=str(config), _client=lambda: client)
    result = dispatch_coordination(Mock(), control, "plan_catalog", {"root_offset": 0})
    assert result["desktop_read_source"] == "local_registry_hub_unavailable"
    assert result["excluded_count"] == 1
    assert result["projects"][0]["plans"][0]["title"] == "Local plan"
    assert "PRIVATE" not in json.dumps(result) and str(denied) not in json.dumps(result)
    client.get.assert_not_called()
    client.close.assert_called_once()
    with closing(sqlite3.connect(state / "preprocess.sqlite3")) as con:
        con.execute("UPDATE projects SET registered_at = registered_at + 1 WHERE root = ?", (str(root.resolve()),))
        con.commit()
    with pytest.raises(RuntimeError, match="Registered projects changed"):
        dispatch_coordination(Mock(), control, "plan_catalog", {
            "root_offset": 1, "registry_revision": result["registry_revision"],
        })
    client.get.assert_not_called()


def test_online_failure_does_not_use_local_fallback(monkeypatch):
    client = Mock()
    client._online.return_value = True
    client.get.return_value = {"success": False, "error": "denied"}
    fallback = Mock(side_effect=AssertionError("unexpected fallback"))
    monkeypatch.setattr("tools.desktop_dispatch_coordination._offline_plan_catalog", fallback)
    control = SimpleNamespace(config=None, _client=lambda: client)
    with pytest.raises(RuntimeError, match="denied"):
        dispatch_coordination(Mock(), control, "plan_catalog", {"root_offset": 0})
    fallback.assert_not_called()
    client.close.assert_called_once()


def test_offline_operations_use_authorized_registered_roots_only(tmp_path, monkeypatch):
    root = tmp_path / "allowed"
    root.mkdir()
    denied = tmp_path / "denied"
    denied.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    with closing(sqlite3.connect(state / "preprocess.sqlite3")) as con:
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, registered_at REAL)")
        con.executemany("INSERT INTO projects VALUES (?,?)",
                        [(str(root.resolve()), time.time()), (str(denied.resolve()), time.time()),
                         (str(root / "missing"), time.time())])
        con.commit()
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        con.execute("CREATE TABLE agent_swarms(swarm_id TEXT PRIMARY KEY, root TEXT, state TEXT, "
                    "receipt_id TEXT, created_at REAL, updated_at REAL)")
        con.executemany("INSERT INTO agent_swarms VALUES (?,?,?,?,?,?)", [
            ("allowed-swarm", str(root.resolve()), "running", None, 1., 2.),
            ("denied-swarm", str(denied.resolve()), "running", None, 1., 2.),
            ("missing-swarm", str(root / "missing"), "failed", None, 1., 2.),
        ])
        con.commit()
    monkeypatch.setattr("local_ai_hub.config.load_config", lambda *a, **k: {
        "server": {"state_dir": str(state)}, "security": {"allowed_roots": [str(root)]},
        "features": {"coord": True},
    })
    client = Mock()
    client._online.return_value = False
    client._readiness_local.connection_refused = True
    result = registered_operations_request(SimpleNamespace(config=None, _client=lambda: client),
                                           {"kind": "swarms", "offset": 0, "limit": 50})
    assert result["desktop_read_source"] == "local_registry_hub_unavailable"
    items = {row["swarm_id"]: row for row in result["items"]}
    assert set(items) == {"allowed-swarm", "missing-swarm"}
    assert items["missing-swarm"]["root_available"] is False
    assert result["scope"]["unavailable_count"] == 1
    assert "denied-swarm" not in json.dumps(result)
    client.get.assert_not_called()


@pytest.mark.parametrize("failure, fallback", [
    ({"success": False, "request_not_sent": True, "outcome_unknown": False,
      "connection_refused": True, "terminal": True, "retryable": False}, True),
    ({"success": False, "request_not_sent": True, "outcome_unknown": False,
      "terminal": True, "retryable": False}, False),
    ({"success": False, "status_code": 403, "terminal": True, "retryable": False}, False),
    ({"success": False, "request_not_sent": False, "outcome_unknown": True,
      "terminal": False, "retryable": False}, False),
    ({"success": False, "status_code": 503, "retryable": True, "terminal": False}, False),
])
def test_projects_fallback_after_reachability_requires_unsent_read(monkeypatch, failure, fallback):
    from tools.desktop import HubControl

    client = Mock()
    client.get.return_value = failure
    control = HubControl()
    monkeypatch.setattr(control, "_client", lambda: client)
    monkeypatch.setattr(control, "_reachable", lambda _: True)
    local = Mock(return_value={"success": True, "snapshot_stale": True})
    monkeypatch.setattr("tools.desktop_offline_projects.offline_projects", local)
    if fallback:
        assert control.read("Projects")["snapshot_stale"] is True
        local.assert_called_once_with(control)
    else:
        with pytest.raises(RuntimeError):
            control.read("Projects")
        local.assert_not_called()
    client.get.assert_called_once()
    client.close.assert_called_once()


def test_offline_projects_preserve_recorded_pause_without_claiming_live_progress(tmp_path, monkeypatch):
    from tools.desktop import HubControl

    allowed = tmp_path / "allowed"
    denied = tmp_path / "denied"
    allowed.mkdir()
    denied.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    with closing(sqlite3.connect(state / "preprocess.sqlite3")) as con:
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, status TEXT, phase TEXT, paused INTEGER, "
                    "retry_after REAL, next_check_at REAL, updated_at REAL, last_error TEXT, registered_at REAL NOT NULL)")
        con.executemany("INSERT INTO projects VALUES (?,?,?,?,?,?,?,?,1.0)", [
            (str(allowed.resolve()), "paused", "inventory", 1, 0, 0, 123, "token=private-secret-value"),
            (str(denied.resolve()), "running", "index", 0, 0, 0, 123, None),
            (str(allowed / "missing"), "paused", "index", 1, 0, 0, 123, "project_root_missing"),
            (str(denied / "missing"), "paused", "index", 1, 0, 0, 123, "private"),
        ])
        con.commit()
    monkeypatch.setattr("local_ai_hub.config.load_config", lambda *a, **k: {
        "server": {"state_dir": str(state)}, "security": {"allowed_roots": [str(allowed)]},
    })
    client = Mock()
    control = HubControl()
    monkeypatch.setattr(control, "_client", lambda: client)
    monkeypatch.setattr(control, "_reachable", lambda _: False)
    client._readiness_local.connection_refused = True
    result = control.read("Projects")
    assert result["snapshot_stale"] is True
    assert result["desktop_read_source"] == "local_registry_hub_unavailable"
    assert result["unavailable_count"] == 1 and result["excluded_count"] == 1
    assert len(result["projects"]) == 2 and str(denied) not in json.dumps(result)
    project = next(p for p in result["projects"] if p["root"] == str(allowed.resolve()))
    assert project["paused"] is True and project["status"] == "unavailable"
    assert project["recorded_phase"] == "inventory" and project["error_code"] is None
    assert project["last_error_short"] == "Recorded error unavailable while Hub is offline."
    assert "private-secret-value" not in json.dumps(result)
    missing = next(p for p in result["projects"] if p["root"] == str(allowed / "missing"))
    assert missing["root_available"] is False and missing["paused"] is True
    assert missing["last_error_short"] == missing["error_code"] == "project_root_missing"
    assert "private" not in json.dumps(result)
    client.get.assert_not_called()
    client.close.assert_called_once()


def test_missing_registration_requires_a_canonical_allowed_ancestor(tmp_path):
    from local_ai_hub.repository_scope import authorized_missing_registration

    allowed = tmp_path / "allowed"
    allowed.mkdir()
    config = {"security": {"allowed_roots": [str(allowed)]}}
    assert authorized_missing_registration(config, str(allowed / "missing")) == str(allowed / "missing")
    assert authorized_missing_registration(config, str(allowed / ".." / "other")) is None
    assert authorized_missing_registration(config, str(tmp_path / "other")) is None
    assert authorized_missing_registration({"security": {"allowed_roots": []}}, str(allowed / "missing")) is None
    assert authorized_missing_registration(config, "relative/missing") is None
