from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub import registered_operation_inventory as inventory
from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
from local_ai_hub.repository_scope import RepositoryScopeError


def test_missing_registration_does_not_reuse_previous_canonical_root():
    for roots in (("/missing", "/present"), ("/present", "/missing")):
        snapshot = SimpleNamespace(
            rows=[SimpleNamespace(root=root) for root in roots],
            registered_count=2, invalid_count=0, complete=True, revision="a" * 64,
        )

        def authorize(_config, root):
            if root == "/missing":
                raise RepositoryScopeError("root is unavailable", "invalid_root")
            return root

        with patch.object(inventory, "registered_project_roots", return_value=snapshot), \
                patch.object(inventory, "authorized_repository_root", side_effect=authorize), \
                patch.object(inventory, "authorized_missing_registration", return_value="/missing"):
            authorized, report = inventory._authorized_scope(_app(), deadline=time.monotonic() + 10)
        assert authorized == ("/present",)
        assert report["unavailable_count"] == 1
        assert report["partial"] is True


def test_expired_parent_budget_does_not_read_registry_or_store():
    import pytest

    with patch.object(inventory, "_authorized_scope") as scope, deadline_scope(MonotonicDeadline.from_timeout(0)):
        with pytest.raises(inventory.OperationInventoryDeadline):
            inventory.read_registered_operation_inventory(_app(), {"kind": ["swarms"]})
    scope.assert_not_called()


def test_parent_budget_bounds_both_inventory_phases():
    @contextmanager
    def store(_path, *, deadline):
        assert deadline <= parent.deadline
        con = _fixture("swarms")
        try:
            yield con
        finally:
            con.close()

    def scope(_app, *, deadline):
        assert deadline <= parent.deadline
        return ("/fixture/a",), {"revision": "a" * 64, "registry_complete": True,
                                 "unchecked_count": 0, "invalid_count": 0, "partial": False}

    parent = MonotonicDeadline.from_timeout(1)
    with deadline_scope(parent), patch.object(inventory, "_authorized_scope", scope), \
            patch.object(inventory, "_read_store_connection", store):
        result = inventory.read_registered_operation_inventory(_app(), {"kind": ["swarms"]})
    assert result["count"] == 1


def test_slow_authorization_can_continue_without_replaying_or_losing_roots():
    import pytest

    snapshot = _snapshot(("/fixture/a", "/fixture/denied", "/fixture/b"))
    snapshot.revision = "a" * 64
    clock = [0.0]

    def authorize(_config, root):
        clock[0] += 1.1
        if root.endswith("denied"):
            raise ValueError("denied")
        return root

    with patch.object(inventory, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time)):
        first, _ = _request("swarms", snapshot=snapshot, authorize=authorize)
        assert first["scope"]["next_offset"] == 2
        assert first["scope"]["partitioned"] and first["total"] is None
        clock[0] = 0
        repeated, _ = _request("swarms", snapshot=snapshot, authorize=authorize,
                               scope_end=2, registry_revision="a" * 64,
                               scope_revision=first["scope"]["revision"])
        assert [row["swarm_id"] for row in repeated["items"]] == [row["swarm_id"] for row in first["items"]]
        clock[0] = 0
        last, calls = _request("swarms", snapshot=snapshot, authorize=authorize,
                               scope_offset=2, registry_revision="a" * 64)
        assert calls["authorize"] == ["/fixture/b"]
        assert last["scope"]["next_offset"] is None
        assert last["items"][0]["swarm_id"] == "swarm-b"
        clock[0] = 0
        with pytest.raises(inventory.OperationInventoryChanged):
            _request("swarms", snapshot=snapshot, authorize=authorize,
                     scope_offset=2, registry_revision="b" * 64)


def test_scope_range_reaches_http_from_mcp():
    from urllib.parse import parse_qs, urlsplit
    from local_ai_hub import mcp_server, mcp_tools_coord
    from local_ai_hub.client import HubClient
    from local_ai_hub.operation_contracts import validate_operation_arguments

    args = {"kind": "swarms", "scope_offset": 2, "scope_end": 5,
            "registry_revision": "a" * 64, "state_revision": "b" * 64}
    assert validate_operation_arguments("local_ai_coord", "operations_inventory", args) is None
    assert validate_operation_arguments("local_ai_coord", "operations_inventory", {**args, "registry_revision": ""})
    client = HubClient.__new__(HubClient)
    with patch.object(client, "get", return_value={"success": True}) as get, \
            patch.object(mcp_server, "CLIENT", client), patch.object(mcp_server, "FEATURES", SimpleNamespace(coord=True)):
        assert mcp_tools_coord.local_ai_coord(action="operations_inventory", **args)["success"]
    query = parse_qs(urlsplit(get.call_args.args[0]).query)
    assert query["scope_offset"] == ["2"] and query["scope_end"] == ["5"]
    assert query["registry_revision"] == ["a" * 64] and query["scope_revision"] == ["b" * 64]


def _fixture(kind: str) -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    now = time.time()
    if kind == "async_jobs":
        con.executescript("""
            CREATE TABLE async_jobs(job_id TEXT PRIMARY KEY, action TEXT, state TEXT,
                created_at REAL, updated_at REAL, attempts INTEGER, cancel_requested INTEGER,
                task_id TEXT, error TEXT, result_json TEXT, payload_json TEXT);
            CREATE TABLE async_job_progress(job_id TEXT, attempt INTEGER, progress_percent REAL,
                PRIMARY KEY(job_id,attempt));
        """)
        for jid, root, state, action, age in (
            ("job-a", "/fixture/a", "running", "reason", 5),
            ("job-b", "/fixture/b", "done", "reason", 10),
            ("job-c", "/fixture/a", "failed", "review", 7200),
            ("job-denied", "/fixture/denied", "running", "reason", 0),
            ("job-unregistered", "/fixture/unregistered", "running", "reason", 0),
            ("job-malformed", None, "running", "reason", 0),
        ):
            body = json.dumps({"root": root, "prompt": "PRIVATE-SENTINEL"}) if root else "not JSON"
            con.execute("INSERT INTO async_jobs VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
                jid, action, state, now - age, now - age, 2, 0,
                "task-fixture", "PRIVATE-SENTINEL" if state == "failed" else "",
                '{"private":"PRIVATE-SENTINEL"}', body,
            ))
        con.executemany("INSERT INTO async_job_progress VALUES (?,?,?)", [
            ("job-a", 1, 99.0), ("job-a", 2, 37.5), ("job-b", 2, 12.0),
        ])
    elif kind == "work_orders":
        con.executescript("""
            CREATE TABLE work_orders(work_id TEXT PRIMARY KEY, root TEXT, task TEXT,
                state TEXT, payload_json TEXT, result_json TEXT, cancel_requested INTEGER,
                created_at REAL, updated_at REAL);
        """)
        for wid, root, state, body, age in (
            ("work-a", "/fixture/a", "running", '{"task_id":"task-a","prompt":"PRIVATE-SENTINEL"}', 3),
            ("work-b", "/fixture/b", "failed", "malformed JSON", 6),
            ("work-unregistered", "/fixture/unregistered", "done", "{}", 0),
            ("work-denied", "/fixture/denied", "done", "{}", 0),
        ):
            con.execute("INSERT INTO work_orders VALUES (?,?,?,?,?,?,?,?,?)", (
                wid, root, "PRIVATE-SENTINEL", state, body, "PRIVATE-SENTINEL",
                int(state == "failed"), now - age, now - age,
            ))
    else:
        con.executescript("""
            CREATE TABLE agent_swarms(swarm_id TEXT PRIMARY KEY, root TEXT, goal TEXT,
                target_paths TEXT, test_command TEXT, author TEXT, state TEXT,
                receipt_id TEXT, created_at REAL, updated_at REAL, history TEXT);
        """)
        for sid, root, state, age in (
            ("swarm-a", "/fixture/a", "CODING", 2),
            ("swarm-b", "/fixture/b", "COMPLETED", 4),
            ("swarm-denied", "/fixture/denied", "running", 0),
            ("swarm-unregistered", "/fixture/unregistered", "running", 0),
        ):
            con.execute("INSERT INTO agent_swarms VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
                sid, root, "PRIVATE-SENTINEL", '["PRIVATE-SENTINEL"]', "PRIVATE-SENTINEL",
                "PRIVATE-SENTINEL", state, "receipt-b" if state == "COMPLETED" else None,
                now - age, now - age, "PRIVATE-SENTINEL",
            ))
    con.commit()
    return con


def _app():
    return SimpleNamespace(
        config={}, preprocessor=object(),
        async_jobs=SimpleNamespace(path="async_jobs", ACTIONS={"reason", "review"},
                                   TERMINAL_STATES={"done", "failed", "cancelled"}),
        work_orchestrator=SimpleNamespace(path="work_orders"),
        swarm=SimpleNamespace(db_path="swarms"),
    )


def _snapshot(roots=("/fixture/a", "/fixture/b", "/fixture/denied"), *, total=3, complete=True):
    return SimpleNamespace(
        registered_count=total,
        rows=tuple(SimpleNamespace(root=root, registered_at=1.0) for root in roots),
        complete=complete, revision="fixture-registry-revision",
    )


def _request(kind, *, snapshot=None, authorize=None, **query):
    calls = {"registry": 0, "authorize": [], "connections": [], "sql": []}
    snapshot = snapshot if snapshot is not None else _snapshot()

    def registry(preprocessor, *, deadline):
        calls["registry"] += 1
        return snapshot

    def allowed(config, root):
        calls["authorize"].append(root)
        if authorize:
            return authorize(config, root)
        if root == "/fixture/denied":
            raise RepositoryScopeError("outside authorized roots", "root_not_allowed", 403)
        return root

    @contextmanager
    def connect(path, *, deadline):
        calls["connections"].append(path)
        con = _fixture(path)
        try:
            con.set_trace_callback(calls["sql"].append)
            con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN")
            yield con
        finally:
            con.close()

    raw = {"kind": [kind], **{name: [str(value)] for name, value in query.items()}}
    with patch.object(inventory, "registered_project_roots", registry),          patch.object(inventory, "authorized_repository_root", allowed),          patch.object(inventory, "_read_store_connection", connect):
        result = inventory.read_registered_operation_inventory(_app(), raw)
    return result, calls


def test_async_global_page_exact_actual_root_progress_and_one_sql_snapshot():
    result, calls = _request("async_jobs", limit=2)
    assert result["total"] == 3 and result["returned_count"] == 2
    assert [row["job_id"] for row in result["items"]] == ["job-a", "job-b"]
    assert [row["root"] for row in result["items"]] == ["/fixture/a", "/fixture/b"]
    assert result["items"][0]["progress_percent"] == 37.5
    assert result["items"][1]["progress_percent"] == 100
    assert result["next_offset"] == 2 and result["has_more"] and not result["complete"]
    assert calls["registry"] == 1 and calls["connections"] == ["async_jobs"]
    selects = [sql for sql in calls["sql"] if sql.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 2, selects
    assert "PRIVATE-SENTINEL" not in json.dumps(result)
    assert result["scope"]["registered_count"] == 3
    assert result["scope"]["checked_count"] == 3
    assert result["scope"]["authorized_count"] == 2
    assert result["scope"]["excluded_count"] == 1
    assert result["scope"]["unchecked_count"] == 0 and result["scope"]["partial"]


def test_operation_scope_revision_fences_changed_registrations():
    import pytest

    first, _ = _request("async_jobs", limit=1)
    revision = first["scope"]["revision"]
    second, _ = _request("async_jobs", offset=1, limit=1, scope_revision=revision)
    assert second["scope"]["revision"] == revision
    with pytest.raises(inventory.OperationInventoryChanged):
        _request("async_jobs", offset=1, limit=1, scope_revision="0" * 64)
    with pytest.raises(ValueError):
        _request("async_jobs", scope_revision="invalid")


def test_async_global_next_page_filters_sort_and_private_error_only_flag():
    result, _ = _request("async_jobs", limit=2, offset=2)
    assert [row["job_id"] for row in result["items"]] == ["job-c"]
    assert result["items"][0]["error_available"] is True
    assert result["next_offset"] is None and not result["has_more"]
    assert "PRIVATE-SENTINEL" not in json.dumps(result)


def test_missing_progress_is_unknown_and_measured_zero_is_preserved():
    row = {"root": "/fixture/a", "job_id": "job-a", "state": "running",
           "created_at": 1., "updated_at": 2., "cancel_requested": 0,
           "task_id": None, "action": "reason", "attempts": 1,
           "progress_percent": None, "error_available": 0}
    unknown = inventory._project_row("async_jobs", row, frozenset({"/fixture/a"}))
    measured = inventory._project_row("async_jobs", {**row, "progress_percent": 0}, frozenset({"/fixture/a"}))
    assert unknown["progress_percent"] is None and not unknown["progress_available"]
    assert measured["progress_percent"] == 0 and measured["progress_available"]


def test_typed_inventory_filters_match_http_and_reject_invalid_values():
    import pytest
    from local_ai_hub.operation_contracts import validate_operation_arguments

    filters = {"state": "running", "sort": "updated_at", "descending": False, "since_seconds": 3600}
    query = inventory.inventory_filter_query("async_jobs", filters)
    assert inventory._query_fields(query)["descending"] is False
    assert query["since_seconds"] == ["3600"]
    args = {"action": "operations_inventory", "kind": "async_jobs", "inventory_filters": filters}
    assert validate_operation_arguments("local_ai_coord", "operations_inventory", args) is None
    for bad in ({"descending": 0}, {"since_seconds": True}, {"root": "/private"}, {"sort": "payload"}):
        assert validate_operation_arguments("local_ai_coord", "operations_inventory", {**args, "inventory_filters": bad})
    with pytest.raises(ValueError):
        inventory.inventory_filter_query("swarms", {"job_action": "reason"})
    filtered, _ = _request("async_jobs", state="running", job_action="reason",
                           since_seconds=3600, sort="action", descending="false")
    assert filtered["total"] == 1 and filtered["items"][0]["job_id"] == "job-a"


def test_work_orders_global_exact_root_and_safe_task_id_without_raw_payload():
    result, calls = _request("work_orders", sort="created_at", descending="false")
    assert result["total"] == 2
    assert [row["work_id"] for row in result["items"]] == ["work-b", "work-a"]
    first, second = result["items"]
    assert first["root"] == "/fixture/b" and first["cancel_requested"] is True
    assert "task_id" not in first
    assert second["root"] == "/fixture/a" and second["task_id"] == "task-a"
    assert "PRIVATE-SENTINEL" not in json.dumps(result)
    assert calls["connections"] == ["work_orders"]
    assert len([sql for sql in calls["sql"] if sql.lstrip().upper().startswith("SELECT")]) == 2


def test_swarms_global_exact_metadata_without_goal_paths_commands_or_author():
    result, calls = _request("swarms")
    assert result["total"] == 2
    assert [row["swarm_id"] for row in result["items"]] == ["swarm-a", "swarm-b"]
    assert [row["root"] for row in result["items"]] == ["/fixture/a", "/fixture/b"]
    assert result["items"][1]["receipt_id"] == "receipt-b"
    assert not ({"goal", "target_paths", "test_command", "author", "history"} &
                set(result["items"][0]))
    assert "PRIVATE-SENTINEL" not in json.dumps(result)
    assert calls["connections"] == ["swarms"]
    filtered, _ = _request("swarms", state="COMPLETED")
    assert filtered["total"] == 1 and filtered["items"][0]["swarm_id"] == "swarm-b"


def test_invalid_state_filters_do_not_report_an_empty_complete_inventory():
    import pytest
    for kind, state in (("swarms", "done"), ("work_orders", "invented")):
        with pytest.raises(ValueError, match="state filter"):
            _request(kind, state=state)


def test_complete_scope_vs_truncated_and_rejected_redirects_are_truthful():
    complete, _ = _request("swarms", snapshot=_snapshot(("/fixture/a", "/fixture/b"), total=2))
    assert complete["scope"]["partial"] is False and complete["complete"] is True
    partial, calls = _request("swarms", snapshot=_snapshot(
        ("/fixture/a", "/fixture/b"), total=4, complete=False),
        authorize=lambda config, root: root if root == "/fixture/a" else "/fixture/other")
    scope = partial["scope"]
    assert scope["registered_count"] == 4 and scope["checked_count"] == 2
    assert scope["authorized_count"] == 1 and scope["excluded_count"] == 1
    assert scope["unchecked_count"] == 2 and scope["partial"] and not partial["complete"]
    assert partial["total"] is None and partial["known_total"] == 1
    assert partial["total_complete"] is False
    assert [row["swarm_id"] for row in partial["items"]] == ["swarm-a"]
    assert "/fixture/other" not in json.dumps(partial)
    assert len(calls["authorize"]) == 2
    assert scope["revision"] != complete["scope"]["revision"]


def test_known_empty_scope_is_not_unknown_or_fake_root():
    result, calls = _request("work_orders", snapshot=_snapshot((), total=0))
    assert result["total"] == 0 and result["complete"] and not result["scope"]["partial"]
    assert calls["connections"] == [] and calls["authorize"] == []


def test_unavailable_root_is_not_a_denied_or_complete_inventory():
    def authorize(_config, root):
        if root.endswith("missing"):
            raise RepositoryScopeError("unavailable", "invalid_root")
        if root.endswith("denied"):
            raise RepositoryScopeError("outside allowlist", "root_not_allowed", 403)
        return root

    result, _ = _request("swarms", snapshot=_snapshot(
        ("/fixture/a", "/fixture/missing", "/fixture/denied")), authorize=authorize)
    assert result["scope"]["unavailable_count"] == 1
    assert result["scope"]["excluded_count"] == 1
    assert result["total"] is None and not result["total_complete"]
    assert "/fixture/missing" not in json.dumps(result)


def test_unchecked_registry_does_not_report_zero_operations():
    result, calls = _request("swarms", snapshot=_snapshot((), total=3, complete=False))
    assert result["items"] == [] and result["known_total"] == 0
    assert result["total"] is None and not result["total_complete"]
    assert not result["complete"] and calls["connections"] == []


def test_unknown_registry_is_unavailable_not_empty_success():
    with patch.object(inventory, "registered_project_roots", return_value=_snapshot(
            (), total=None, complete=False)),          patch.object(inventory, "_read_store_connection", side_effect=AssertionError("store touched")):
        try:
            inventory.read_registered_operation_inventory(_app(), {"kind": ["swarms"]})
        except inventory.OperationInventoryUnavailable:
            pass
        else:
            raise AssertionError("unknown inventory was claimed empty")


def test_unknown_store_and_sql_failure_are_unavailable_not_zero():
    app = _app()
    app.swarm = None
    try:
        inventory.read_registered_operation_inventory(app, {"kind": ["swarms"]})
    except inventory.OperationInventoryUnavailable:
        pass
    else:
        raise AssertionError("missing store was claimed available")
    with patch.object(inventory, "registered_project_roots", return_value=_snapshot(
            ("/fixture/a",), total=1)),          patch.object(inventory, "authorized_repository_root", side_effect=lambda config, root: root),          patch.object(inventory, "_read_store_connection", side_effect=sqlite3.OperationalError("busy PRIVATE-SENTINEL")):
        try:
            inventory.read_registered_operation_inventory(_app(), {"kind": ["swarms"]})
        except inventory.OperationInventoryUnavailable as exc:
            assert "PRIVATE-SENTINEL" not in str(exc)
        else:
            raise AssertionError("failed SQL was claimed empty")


def test_query_rejects_root_injection_duplicates_unknown_kind_invalid_filters_and_bounds():
    invalid = (
        {"kind": ["async_jobs"], "root": [""]}, {"kind": ["async_jobs", "swarms"]},
        {"kind": ["unsupported"]}, {"kind": ["swarms"], "limit": ["101"]},
        {"kind": ["swarms"], "offset": ["2147483648"]}, {"kind": ["swarms"], "sort": ["action"]},
        {"kind": ["swarms"], "job_action": ["reason"]},
        {"kind": ["work_orders"], "since_seconds": ["3600"]},
        {"kind": ["async_jobs"], "state": ["bogus"]},
        {"kind": ["async_jobs"], "job_action": ["bogus"]},
        {"kind": ["async_jobs"], "since_seconds": ["42"]},
        {"kind": ["async_jobs"], "descending": ["yes"]},
    )
    with patch.object(inventory, "registered_project_roots", side_effect=AssertionError("registry touched")):
        for query in invalid:
            try:
                inventory.read_registered_operation_inventory(_app(), query)
            except ValueError:
                continue
            raise AssertionError(f"unvalidated request {query!r}")


def test_operation_inventory_continues_beyond_old_offset_limit():
    from local_ai_hub.operation_contracts import validate_operation_arguments

    args = {"action": "operations_inventory", "kind": "swarms", "offset": 100001, "limit": 1}
    assert validate_operation_arguments("local_ai_coord", "operations_inventory", args) is None
    with patch.object(inventory, "registered_project_roots", return_value=_snapshot(
            ("/fixture/a",), total=1)), patch.object(
            inventory, "authorized_repository_root", side_effect=lambda config, root: root):
        @contextmanager
        def connection(path, *, deadline):
            yield None

        row = {"root": "/fixture/a", "swarm_id": "swarm-x", "state": "CODING",
               "created_at": 1.0, "updated_at": 2.0, "receipt_id": None}
        with patch.object(inventory, "_read_store_connection", connection), patch.object(
                inventory, "_page_rows", return_value=(100003, [row])):
            result = inventory.read_registered_operation_inventory(
                _app(), {"kind": ["swarms"], "offset": ["100001"], "limit": ["1"]})
    assert result["next_offset"] == 100002 and result["has_more"]
    assert not result["pagination_limited"]


def test_http_handler_maps_exact_invalid_and_unavailable_without_leaking_detail():
    from local_ai_hub import http_server
    from local_ai_hub.http_api_get import HttpGetMixin

    sent = []
    handler = SimpleNamespace(_send=lambda status, result: sent.append((status, result)))
    query = {"kind": ["swarms"]}
    expected = {"success": True, "kind": "swarms", "items": []}
    with patch.object(http_server, "APP", _app()):
        with patch.object(inventory, "read_registered_operation_inventory", return_value=expected):
            HttpGetMixin._handle_get_registered_operations(handler, query)
        with patch.object(inventory, "read_registered_operation_inventory", side_effect=ValueError("Invalid fixture")):
            HttpGetMixin._handle_get_registered_operations(handler, query)
        with patch.object(inventory, "read_registered_operation_inventory",
                          side_effect=inventory.OperationInventoryUnavailable("PRIVATE-SENTINEL")):
            HttpGetMixin._handle_get_registered_operations(handler, query)
    assert [status for status, _ in sent] == [200, 400, 503]
    assert sent[0][1] == expected
    assert sent[1][1]["error_code"] == "invalid_operation_inventory_query"
    assert sent[1][1]["terminal"] is True and sent[1][1]["retryable"] is False
    assert sent[2][1]["error_code"] == "operation_inventory_unavailable"
    assert sent[2][1]["retryable"] is True and "PRIVATE-SENTINEL" not in json.dumps(sent[2][1])


def test_route_is_exact_monitor_and_operator_read_across_modes():
    from local_ai_hub import http_server
    from local_ai_hub.http_route_registry import TELEMETRY_SAFE_GET_ROUTE_LABELS, select_get_handler

    path = "/api/operations/inventory"
    assert select_get_handler(path) == "_handle_get_registered_operations"
    assert path in TELEMETRY_SAFE_GET_ROUTE_LABELS
    assert path in http_server.MONITOR_PATHS
    assert path in http_server.HTTP_MODE_OPERATOR_GET_PATHS
    assert http_server._http_admin_action("GET", path) == "status.read"


def test_real_shared_registration_snapshot_and_real_sql_join_exclude_unregistered_root():
    from pathlib import Path
    import os

    fixture_a = str(Path("C:/synthetic-fixture/a" if os.name == "nt" else "/fixture/a"))
    fixture_denied = str(Path("C:/synthetic-fixture/denied" if os.name == "nt" else "/fixture/denied"))
    calls = []

    def registry_connection(*, deadline):
        calls.append("registry")
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, registered_at REAL)")
        con.executemany("INSERT INTO projects VALUES (?,?)", [(fixture_denied, 2.0), (fixture_a, 1.0)])
        con.commit()
        con.execute("PRAGMA query_only=ON")
        con.execute("BEGIN")
        return con

    @contextmanager
    def connect(path, *, deadline):
        calls.append(path)
        con = _fixture(path)
        con.execute("UPDATE agent_swarms SET root=? WHERE root='/fixture/a'", (fixture_a,))
        con.execute("UPDATE agent_swarms SET root=? WHERE root='/fixture/denied'", (fixture_denied,))
        con.commit()
        try:
            con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN")
            yield con
        finally:
            con.close()

    def authorize(config, root):
        if root == fixture_a:
            return root
        raise RepositoryScopeError("outside authorized roots", "root_not_allowed", 403)

    app = _app()
    app.preprocessor = SimpleNamespace(_read_connection=registry_connection)
    with patch.object(inventory, "authorized_repository_root", authorize),          patch.object(inventory, "_read_store_connection", connect):
        result = inventory.read_registered_operation_inventory(app, {"kind": ["swarms"]})
    assert calls == ["registry", "swarms"]
    assert result["total"] == 1 and result["items"][0]["root"] == fixture_a
    assert result["items"][0]["swarm_id"] == "swarm-a"
    assert result["scope"]["registered_count"] == 2 and result["scope"]["authorized_count"] == 1
    assert result["scope"]["partial"] and len(result["scope"]["registry_revision"]) == 64
