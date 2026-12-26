from unittest.mock import Mock, patch
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from local_ai_hub.client import HubClient
from local_ai_hub.operation_contracts import validate_operation_arguments


def test_catalog_coord_contracts_use_rootless_bounded_get():
    client = HubClient.__new__(HubClient)
    with patch.object(client, "get", return_value={"success": True}) as get:
        assert client.coord("plan_catalog", offset=32, state_revision="a" * 64)["success"]
        path = urlsplit(get.call_args.args[0])
        assert path.path == "/api/coord/plan-catalog"
        assert parse_qs(path.query) == {"root_offset": ["32"], "registry_revision": ["a" * 64]}
        assert client.coord("operations_inventory", kind="work_orders", offset=50, limit=50)["success"]
        path = urlsplit(get.call_args.args[0])
        assert path.path == "/api/operations/inventory"
        assert parse_qs(path.query) == {"kind": ["work_orders"], "offset": ["50"], "limit": ["50"]}
        assert client.coord("operations_inventory", kind="work_orders", offset=50, state_revision="a" * 64)["success"]
        assert parse_qs(urlsplit(get.call_args.args[0]).query)["scope_revision"] == ["a" * 64]
        assert get.call_count == 3
        assert not get.call_args.kwargs["requires_heavy_work"]
        assert not client.coord("plan_catalog", offset=32)["success"]
        assert not client.coord("operations_inventory", kind="work_orders", root="/foreign")["success"]
        assert get.call_count == 3


def test_catalog_contract_rejects_foreign_scope_and_bad_pagination():
    for action, args in (
        ("plan_catalog", {"root": "/foreign"}),
        ("plan_catalog", {"offset": 1}),
        ("plan_catalog", {"offset": True}),
        ("operations_inventory", {"kind": "swarms", "limit": 101}),
        ("operations_inventory", {"kind": "invalid"}),
    ):
        assert validate_operation_arguments("local_ai_coord", action, args)
    assert not validate_operation_arguments("local_ai_coord", "plan_catalog", {})
    assert not validate_operation_arguments("local_ai_coord", "operations_inventory", {"kind": "swarms"})


def test_plan_catalog_size_is_validated_and_forwarded():
    client = HubClient.__new__(HubClient)
    for limit in (0, 33, True, "2"):
        assert validate_operation_arguments("local_ai_coord", "plan_catalog", {"limit": limit})
    with patch.object(client, "get", return_value={"success": True}) as get:
        assert client.coord("plan_catalog", limit=2)["success"]
        assert parse_qs(urlsplit(get.call_args.args[0]).query) == {"root_offset": ["0"], "page_size": ["2"]}


def test_desktop_registered_operations_dispatch_rejects_root_injection():
    import pytest
    from tools import desktop_dispatch_observability as dispatch

    with patch.object(dispatch, "checked_get", return_value={"success": True}) as get:
        assert dispatch.registered_operations_request(Mock(), {"kind": "swarms", "offset": 0, "limit": 50})["success"]
        assert get.call_args.args[1] == "/api/operations/inventory?kind=swarms&offset=0&limit=50"
        with pytest.raises(ValueError):
            dispatch.registered_operations_request(Mock(), {"kind": "swarms", "offset": 0, "limit": 50, "root": "/foreign"})
        assert get.call_count == 1


def test_mcp_catalog_dispatch_and_mode_classification():
    from local_ai_hub import mcp_server, mcp_tools_coord

    client = Mock()
    client.coord.return_value = {"success": True}
    with patch.object(mcp_server, "CLIENT", client), patch.object(mcp_server, "FEATURES", SimpleNamespace(coord=True)):
        assert mcp_tools_coord.local_ai_coord(action="plan_catalog", offset=32, state_revision="a" * 64)["success"]
        client.coord.assert_called_once_with(action="plan_catalog", offset=32, state_revision="a" * 64)
        assert not mcp_tools_coord.local_ai_coord(action="operations_inventory", root="/foreign", kind="swarms")["success"]
        assert client.coord.call_count == 1
    for action in ("plan_catalog", "operations_inventory"):
        assert mcp_server._classify_mcp_operation("local_ai_coord", {"action": action}) == (action, False)


def test_inventory_filters_reach_http_from_mcp():
    from local_ai_hub import mcp_server, mcp_tools_coord

    client = HubClient.__new__(HubClient)
    filters = {"state": "running", "sort": "updated_at", "descending": False, "since_seconds": 3600}
    with patch.object(client, "get", return_value={"success": True}) as get, \
            patch.object(mcp_server, "CLIENT", client), patch.object(mcp_server, "FEATURES", SimpleNamespace(coord=True)):
        assert mcp_tools_coord.local_ai_coord(action="operations_inventory", kind="async_jobs",
                                             inventory_filters=filters)["success"]
        query = parse_qs(urlsplit(get.call_args.args[0]).query)
        assert query["state"] == ["running"] and query["descending"] == ["false"]
        assert query["since_seconds"] == ["3600"] and query["sort"] == ["updated_at"]


def test_desktop_catalog_continuation_requires_directory_and_registry_revisions():
    import pytest
    from tools import desktop_dispatch_coordination as dispatch
    from tools import desktop_dispatch_observability as observability

    args = {"root_offset": 0, "registry_revision": "a" * 64,
            "plan_offset": 25, "plan_revision": "b" * 64}
    with patch.object(observability, "checked_get", return_value={"success": True}) as get:
        assert dispatch.dispatch_coordination(Mock(), Mock(), "plan_catalog", args)["success"]
        query = parse_qs(urlsplit(get.call_args.args[1]).query)
        assert query["plan_offset"] == ["25"]
        for field in ("registry_revision", "plan_revision"):
            with pytest.raises(ValueError):
                dispatch.dispatch_coordination(Mock(), Mock(), "plan_catalog", {k: v for k, v in args.items() if k != field})
        assert get.call_count == 1


def test_desktop_catalog_accepts_backend_cursor_range():
    import pytest
    from local_ai_hub.registered_project_snapshot import MAX_REGISTRY_OFFSET
    from tools import desktop_dispatch_coordination as dispatch
    from tools import desktop_dispatch_observability as observability

    args = {"root_offset": 100001, "registry_revision": "a" * 64,
            "plan_offset": 4097, "plan_revision": "b" * 64}
    with patch.object(observability, "checked_get", return_value={"success": True}) as get:
        assert dispatch.dispatch_coordination(Mock(), Mock(), "plan_catalog", args)["success"]
        query = parse_qs(urlsplit(get.call_args.args[1]).query)
        assert query["root_offset"] == ["100001"] and query["plan_offset"] == ["4097"]
        for field in ("root_offset", "plan_offset"):
            for invalid in (-1, True, MAX_REGISTRY_OFFSET + 1):
                with pytest.raises(ValueError):
                    dispatch.dispatch_coordination(Mock(), Mock(), "plan_catalog", {**args, field: invalid})
        assert get.call_count == 1


def test_desktop_operations_bridge_accepts_backend_cursor_range():
    import pytest
    from local_ai_hub.registered_project_snapshot import MAX_REGISTRY_OFFSET
    from tools import desktop_dispatch_observability as dispatch

    with patch.object(dispatch, "checked_get", return_value={"success": True}) as get:
        args = {"kind": "work_orders", "offset": 100001, "limit": 50}
        assert dispatch.registered_operations_request(Mock(), args)["success"]
        assert parse_qs(urlsplit(get.call_args.args[1]).query)["offset"] == ["100001"]
        for invalid in (-1, True, MAX_REGISTRY_OFFSET + 1):
            with pytest.raises(ValueError):
                dispatch.registered_operations_request(Mock(), {**args, "offset": invalid})
        assert get.call_count == 1


def test_desktop_operations_bridge_forwards_scope_revision():
    import pytest
    from tools import desktop_dispatch_observability as dispatch

    args = {"kind": "work_orders", "offset": 50, "limit": 50, "scope_revision": "a" * 64}
    with patch.object(dispatch, "checked_get", return_value={"success": True}) as get:
        assert dispatch.registered_operations_request(Mock(), args)["success"]
        query = parse_qs(urlsplit(get.call_args.args[1]).query)
        assert query["scope_revision"] == ["a" * 64] and query["offset"] == ["50"]
        for invalid in (None, "A" * 64, "a" * 63, 123):
            with pytest.raises(ValueError):
                dispatch.registered_operations_request(Mock(), {**args, "scope_revision": invalid})
        assert get.call_count == 1
