from __future__ import annotations

from contextlib import closing
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from local_ai_hub import http_server, swarm as swarm_module
from local_ai_hub.swarm import SwarmCoordinator


def _insert(coordinator, entries):
    with closing(coordinator._connect()) as con, con:
        con.executemany(
            "INSERT INTO agent_swarms (swarm_id, goal, target_paths, test_command, author, root, state, "
            "receipt_id, history, created_at, updated_at, version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [(identity, f"Goal {identity}", "[]", "", "test", root, state, None, "[]", 1.0, updated, 1)
             for identity, root, state, updated in entries],
        )


@pytest.fixture
def inventory(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    coordinator = SwarmCoordinator(tmp_path / "state.sqlite")
    records = [(f"swarm-{index:03}", str(root), "CODING", float(index // 3)) for index in range(125)]
    records += [(f"failed-{index}", str(root), "FAILED", 1000.0) for index in range(10)]
    records += [(f"foreign-{index}", str(other), "CODING", 2000.0) for index in range(5)]
    _insert(coordinator, records)
    return coordinator, root, other, records


def test_swarm_default_limit_and_count_keep_existing_meaning(inventory):
    coordinator, root, _, _ = inventory
    page = coordinator.list_swarms(root=str(root))
    assert len(page["swarms"]) == page["count"] == page["returned_count"] == 50
    assert page["limit"] == 50
    assert page["offset"] == 0
    assert page["total"] == 135
    assert page["has_more"] is True
    assert page["next_offset"] == 50
    assert page["complete"] is False
    assert page["pagination_limited"] is False


def test_swarm_pages_reach_every_matching_record_with_stable_tie_order(inventory):
    coordinator, root, _, records = inventory
    expected = [entry[0] for entry in sorted(
        (entry for entry in records if entry[1] == str(root) and entry[2] == "CODING"),
        key=lambda entry: (-entry[3], entry[0]),
    )]
    collected = []
    for offset, expected_size in ((0, 50), (50, 50), (100, 25), (150, 0)):
        page = coordinator.list_swarms(root=str(root), state="CODING", limit=50, offset=offset)
        assert page["total"] == 125
        assert page["count"] == page["returned_count"] == len(page["swarms"]) == expected_size
        assert page["offset"] == offset
        assert page["limit"] == 50
        assert page["has_more"] == (offset < 100)
        assert page["next_offset"] == (offset + expected_size if offset < 100 else None)
        assert page["complete"] is False
        collected.extend(row["swarm_id"] for row in page["swarms"])
    assert collected == expected
    assert len(set(collected)) == 125


def test_swarm_empty_inventory_is_complete_only_on_initial_page(inventory):
    coordinator, root, _, _ = inventory
    for offset in (0, 100000):
        page = coordinator.list_swarms(root=str(root), state="COMPLETED", offset=offset)
        assert page["total"] == page["count"] == page["returned_count"] == 0
        assert page["swarms"] == []
        assert page["has_more"] is False
        assert page["next_offset"] is None
        assert page["complete"] == (offset == 0)
        assert page["pagination_limited"] is False


@pytest.mark.parametrize("kwargs", [
    {"limit": 0}, {"limit": 101}, {"limit": True}, {"limit": "50"},
    {"offset": -1}, {"offset": 100001}, {"offset": True}, {"offset": 1.5},
])
def test_swarm_invalid_page_is_rejected_before_database_read(monkeypatch, inventory, kwargs):
    coordinator, _, _, _ = inventory
    monkeypatch.setattr(coordinator, "_connect", lambda: pytest.fail("invalid page queried database"))
    with pytest.raises(ValueError, match="limit must be an integer"):
        coordinator.list_swarms(**kwargs)


def test_swarm_offset_safety_cap_does_not_advertise_invalid_next_page(monkeypatch, inventory):
    coordinator, root, _, _ = inventory
    monkeypatch.setattr(swarm_module, "MAX_SWARM_PAGE_OFFSET", 2)
    page = coordinator.list_swarms(root=str(root), limit=2, offset=2)
    assert page["has_more"] is True
    assert page["next_offset"] is None
    assert page["pagination_limited"] is True
    assert page["complete"] is False


def test_swarm_total_and_rows_share_one_database_snapshot(monkeypatch, inventory):
    coordinator, root, _, _ = inventory
    original_connect = coordinator._connect
    mutated = False

    class ConcurrentWriter:
        def __init__(self):
            self.connection = original_connect()

        def __getattr__(self, name):
            return getattr(self.connection, name)

        def execute(self, sql, parameters=()):
            nonlocal mutated
            cursor = self.connection.execute(sql, parameters)
            if sql.startswith("SELECT COUNT(*)") and not mutated:
                # Count has established a read snapshot. Commit a concurrent
                # state change before the page SELECT runs on that connection.
                with closing(original_connect()) as writer, writer:
                    writer.execute("UPDATE agent_swarms SET state='FAILED' WHERE root=? AND state='CODING'", (str(root),))
                mutated = True
            return cursor

    monkeypatch.setattr(coordinator, "_connect", ConcurrentWriter)
    page = coordinator.list_swarms(root=str(root), state="CODING", limit=100)
    assert mutated is True
    assert page["total"] == 125
    assert page["returned_count"] == 100
    assert all(row["state"] == "CODING" for row in page["swarms"])
    after = coordinator.list_swarms(root=str(root), state="CODING")
    assert after["total"] == after["returned_count"] == 0


def _dispatch(monkeypatch, coordinator, root, query):
    app = SimpleNamespace(
        config={"security": {"allowed_roots": [str(root)]}},
        debug_traces=SimpleNamespace(enabled=False), swarm=coordinator,
    )
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    handler = object.__new__(http_server.Handler)
    handler.command = "GET"
    handler.path = "/api/agent-state/swarm?" + urlencode(query, doseq=True)
    handler.headers = {}
    handler.client_address = ("127.0.0.1", 12345)
    handler.server = SimpleNamespace(check_rate_limit=lambda: True)
    handler._validate_host_and_origin = lambda: True
    handler._begin_trace = lambda *_args: None
    responses = []
    handler._send = lambda status, payload, **_kwargs: responses.append((status, payload))
    handler.do_GET()
    assert len(responses) == 1
    return responses[0]


def test_swarm_http_pages_preserve_root_filter_and_default_limit(monkeypatch, inventory):
    coordinator, root, _, _ = inventory
    status, initial = _dispatch(monkeypatch, coordinator, root, {"root": str(root), "state": "CODING"})
    assert status == 200
    assert initial["limit"] == 50
    assert initial["count"] == 50
    assert initial["total"] == 125
    status, final = _dispatch(monkeypatch, coordinator, root, {
        "root": str(root), "state": "CODING", "limit": 100, "offset": 100,
    })
    assert status == 200
    assert final["limit"] == 100
    assert final["offset"] == 100
    assert final["count"] == final["returned_count"] == 25
    assert final["total"] == 125
    assert final["has_more"] is False
    assert final["next_offset"] is None
    assert all(not row["swarm_id"].startswith("foreign") for row in final["swarms"])


@pytest.mark.parametrize("change", [
    {"limit": ""}, {"limit": 0}, {"limit": 101}, {"limit": "1.5"}, {"limit": "١"}, {"limit": [1, 2]},
    {"offset": -1}, {"offset": 100001}, {"offset": ""}, {"offset": "true"}, {"offset": [0, 1]},
])
def test_swarm_http_invalid_page_never_reads_inventory(monkeypatch, inventory, change):
    coordinator, root, _, _ = inventory
    monkeypatch.setattr(coordinator, "list_swarms", lambda **_kwargs: pytest.fail("invalid page queried inventory"))
    status, body = _dispatch(monkeypatch, coordinator, root, {"root": str(root), **change})
    assert status == 400
    assert body["error_code"] == "invalid_page"


def test_swarm_http_offset_does_not_bypass_authorized_root(monkeypatch, inventory):
    coordinator, root, other, _ = inventory
    monkeypatch.setattr(coordinator, "list_swarms", lambda **_kwargs: pytest.fail("unauthorized page queried inventory"))
    status, body = _dispatch(monkeypatch, coordinator, root, {"root": str(other), "limit": 100, "offset": 100})
    assert status == 403
    assert body["error_code"] == "root_not_allowed"
