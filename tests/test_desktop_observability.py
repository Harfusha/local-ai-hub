"""Read-only desktop observability routes and their result identity boundaries."""
from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, call
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from tools import desktop


@pytest.fixture
def hub(monkeypatch, tmp_path):
    factory = MagicMock()
    client = factory.return_value
    client._online.return_value = True
    monkeypatch.setattr(desktop, "HubClient", factory)
    root = tmp_path / "project & čtení #1"
    root.mkdir()
    return SimpleNamespace(
        factory=factory, client=client, control=desktop.HubControl("selected-config.toml"),
        root=str(root.resolve()),
    )


def dispatch(hub, op, args=None, result=None):
    if result is not None:
        hub.client.get.return_value = result
    return desktop.dispatch(hub.control, {"op": op, "args": args or {}})


def catalog():
    return {"success": True, "default_source": "hub", "sources_truncated": False, "sources": [
        {"id": "hub", "label": "Hub", "family": "hub", "archived": False,
         "available": True, "size_bytes": 1024, "modified_at": 1_798_000_000.0},
        {"id": "hub.1", "label": "Hub archive 1", "family": "hub", "archived": True,
         "available": True, "size_bytes": 512, "modified_at": 1_797_000_000.0},
        {"id": "llama_cpp", "label": "llama.cpp", "family": "llama_cpp", "archived": False,
         "available": False, "size_bytes": None, "modified_at": None, "reason": "Not created"},
    ]}


def agent_source(**changes):
    return {"id": "agent_telemetry", "family": "agent_telemetry", "label": "Agent telemetry",
            "available": True, "archived": False, "size_bytes": 1024, "modified_at": 1_798_000_000.0,
            **changes}


def log_page(**changes):
    return {"success": True, "source": "hub", "before": None,
            "lines": ["2026-11-30 12:00:00,000 ERROR local_ai_hub.worker Failure",
                      "Traceback (most recent call last):", "  raise ValueError('čtení')"],
            "available": True, "has_more": True, "next_cursor": "opaque_older-1",
            "range_start": 10, "range_end": 400, "snapshot_end": 400,
            "truncated": False, "byte_limit_reached": False, **changes}


def inventory_page(hub, op, *, offset=0, total=1):
    returned = min(100, max(0, total - offset))
    more = offset + returned < total
    limited = more and offset + returned > 100_000
    key, identity = ("swarms", "swarm_id") if op == "swarm_page" else ("daemons", "daemon_id")
    return {"success": True, "root": hub.root, "task_id": "task_1",
            key: [{identity: f"record_{index}"} for index in range(offset, offset + returned)],
            "offset": offset, "limit": 100, "total": total, "returned_count": returned,
            "count": returned if op == "swarm_page" else total,
            "has_more": more, "next_offset": offset + returned if more and not limited else None,
            "complete": offset == 0 and not more, "pagination_limited": limited}


@pytest.mark.parametrize("op", [
    "log_sources", "repair_priorities", "swarm_page", "swarm_detail",
    "task_blackboard", "daemon_status", "log_tail",
])
def test_observability_reads_are_fixed_get_routes_without_autostart(hub, op):
    args = {"root": hub.root, "route": "/api/maintenance/reset", "confirmed": True}
    task = "task/čtení?x=1&z=2#fragment"
    identity = "record/čtení?x=1&z=2#fragment"
    if op == "log_sources":
        expected_path, query, payload = "/api/logs/sources", {}, catalog()
    elif op == "repair_priorities":
        args["offset"] = 25
        expected_path, query = "/api/repair-priorities", {"error_offset": ["25"]}
        payload = {"success": True, "priorities": [{"kind": "error", "name": "worker"}],
                   "coverage": {"error_offset": 25, "next_error_offset": 50}}
    elif op == "swarm_page":
        args["state"] = "waiting & review"
        expected_path, query = "/api/agent-state/swarm", {
            "root": [hub.root], "limit": ["100"], "offset": ["0"], "state": [args["state"]]}
        payload = inventory_page(hub, op)
    elif op == "swarm_detail":
        args["id"] = identity
        expected_path = "/api/agent-state/swarm/" + quote(identity, safe="")
        query = {"root": [hub.root]}
        payload = {"success": True, "swarm_id": identity, "root": hub.root}
    elif op == "task_blackboard":
        args.update(task_id=task, board_id=task + ":planning", section="results/čtení?x=1&z=2")
        expected_path, query = "/api/agent-state/blackboard", {
            "root": [hub.root], "task_id": [task], "board_id": [args["board_id"]],
            "section": [args["section"]]}
        payload = {"success": True, "board_id": args["board_id"],
                   "section": {"section": args["section"], "content": "literal evidence"}}
    elif op == "daemon_status":
        args.update(task_id=task, id=identity)
        expected_path, query = "/api/agent-state/daemons", {
            "root": [hub.root], "task_id": [task], "daemon_id": [identity]}
        payload = {"success": True, "daemon_id": identity, "root": hub.root,
                   "task_id": task, "log_tail": "literal stdout"}
    else:
        args.update(source="hub.1", before="opaque_page-2", lines=100)
        expected_path, query = "/api/logs/tail", {
            "source": ["hub.1"], "before": ["opaque_page-2"], "lines": ["100"]}
        payload = log_page(source="hub.1", before="opaque_page-2")

    result = dispatch(hub, op, args, payload)

    assert result is payload
    hub.factory.assert_called_once_with(config_path="selected-config.toml", auto_start=False)
    hub.client._online.assert_called_once_with(timeout=2.0)
    hub.client.get.assert_called_once()
    request_path = hub.client.get.call_args.args[0]
    split = urlsplit(request_path)
    assert split.path == expected_path
    assert parse_qs(split.query) == query
    assert not split.fragment
    assert hub.client.get.call_args.kwargs == {"timeout": 15.0, "requires_heavy_work": False}
    hub.client.post.assert_not_called()
    hub.client.close.assert_called_once()
    if op in {"swarm_page", "swarm_detail", "task_blackboard", "daemon_status"}:
        assert result["desktop_root"] == hub.root
    if op in {"task_blackboard", "daemon_status"}:
        assert result["desktop_task_id"] == task
    if op == "task_blackboard":
        assert result["desktop_section"] == args["section"]
    if op == "swarm_page":
        assert result["desktop_swarm_state"] == args["state"]


@pytest.mark.parametrize("op", ["log_sources", "repair_priorities", "swarm_page", "task_blackboard", "daemon_status", "log_tail"])
def test_offline_observability_never_issues_a_get_or_write(hub, op):
    hub.client._online.return_value = False
    with pytest.raises(RuntimeError, match="not reachable"):
        dispatch(hub, op, {"root": hub.root, "task_id": "task_1", "source": "hub"})
    hub.factory.assert_called_once_with(config_path="selected-config.toml", auto_start=False)
    hub.client.get.assert_not_called()
    hub.client.post.assert_not_called()
    hub.client.close.assert_called_once()


@pytest.mark.parametrize("op", ["swarm_page", "swarm_detail", "task_blackboard", "daemon_status"])
@pytest.mark.parametrize("root", [None, "", "  "])
def test_scoped_reads_require_an_explicit_repository_before_creating_a_client(hub, op, root):
    with pytest.raises(ValueError, match="explicit repository"):
        dispatch(hub, op, {"root": root, "id": "selected", "task_id": "task_1"})
    hub.factory.assert_not_called()


@pytest.mark.parametrize("op", ["task_blackboard", "daemon_status"])
@pytest.mark.parametrize("task", [None, "", "  ", "task_1\x00", " task_1", 12, True])
def test_task_bound_reads_require_a_typed_exact_task_id(hub, op, task):
    with pytest.raises(ValueError):
        dispatch(hub, op, {"root": hub.root, "task_id": task})
    hub.factory.assert_not_called()


@pytest.mark.parametrize("op,field,value", [
    ("swarm_detail", "id", ""),
    ("swarm_detail", "id", "swarm_1\x00"),
    ("swarm_page", "state", "running "),
    ("swarm_page", "state", "x" * 41),
    ("task_blackboard", "board_id", " board"),
    ("task_blackboard", "section", "x" * 201),
    ("daemon_status", "id", True),
])
def test_malformed_record_selection_is_rejected_before_io(hub, op, field, value):
    with pytest.raises(ValueError):
        dispatch(hub, op, {"root": hub.root, "task_id": "task_1", field: value})
    hub.factory.assert_not_called()


def test_blackboard_defaults_to_the_selected_task_and_marks_all_sections(hub):
    payload = {"success": True, "board_id": "task_1", "sections": {
        "notes": {"section": "notes", "content": "literal evidence"}}}
    result = dispatch(hub, "task_blackboard", {"root": hub.root, "task_id": "task_1"}, payload)
    assert result["board_id"] == "task_1"
    assert result["desktop_section"] == ""
    assert parse_qs(urlsplit(hub.client.get.call_args.args[0]).query) == {
        "root": [hub.root], "task_id": ["task_1"], "board_id": ["task_1"]}


@pytest.mark.parametrize("op,changes", [
    ("swarm_detail", {"swarm_id": "other"}),
    ("swarm_detail", {"root": "/different/repository"}),
    ("task_blackboard", {"board_id": "other"}),
    ("task_blackboard", {"section": {"section": "other", "content": "wrong evidence"}}),
    ("daemon_status", {"daemon_id": "other"}),
    ("daemon_status", {"root": "/different/repository"}),
    ("daemon_status", {"task_id": "different_task"}),
])
def test_selected_record_response_cannot_be_relabelled_as_another_identity(hub, op, changes):
    args = {"root": hub.root, "task_id": "task_1", "id": "record_1", "board_id": "task_1", "section": "notes"}
    payload = {"success": True, "swarm_id": "record_1", "root": hub.root,
               "daemon_id": "record_1", "task_id": "task_1", "board_id": "task_1",
               "section": {"section": "notes", "content": "evidence"}, **changes}
    with pytest.raises(RuntimeError, match="does not match"):
        dispatch(hub, op, args, payload)
    assert "desktop_root" not in payload
    assert "desktop_task_id" not in payload
    hub.client.close.assert_called_once()


@pytest.mark.parametrize("changes", [
    {"root": "/different/repository"},
    {"task_id": "different_task"},
    {"daemons": {}},
    {"daemons": [None]},
    {"daemons": [{"daemon_id": "daemon_1"}] * 101},
])
def test_process_inventory_is_bounded_and_matches_its_task_scope(hub, changes):
    payload = {"success": True, "root": hub.root, "task_id": "task_1", "daemons": [], **changes}
    with pytest.raises(RuntimeError):
        dispatch(hub, "daemon_status", {"root": hub.root, "task_id": "task_1"}, payload)
    hub.client.close.assert_called_once()


def test_process_inventory_keeps_server_completeness_and_selected_task(hub):
    payload = inventory_page(hub, "daemon_status", total=104)
    result = dispatch(hub, "daemon_status", {"root": hub.root, "task_id": "task_1"}, payload)
    assert result is payload
    assert result["desktop_task_id"] == "task_1"
    assert result["complete"] is False
    assert result["has_more"] is True
    assert result["total"] == 104
    assert len(result["daemons"]) == 100


@pytest.mark.parametrize("op", ["swarm_page", "daemon_status"])
def test_paged_inventory_reaches_records_beyond_the_first_hundred_in_exact_scope(hub, op):
    payloads = [inventory_page(hub, op, offset=offset, total=203) for offset in (0, 100, 200)]
    hub.client.get.side_effect = payloads
    seen = []
    offset = 0
    key, identity = ("swarms", "swarm_id") if op == "swarm_page" else ("daemons", "daemon_id")
    for expected in payloads:
        result = dispatch(hub, op, {"root": hub.root, "task_id": "task_1", "state": "running",
                                    "offset": offset, "limit": 100_000})
        assert result is expected
        assert result["desktop_root"] == hub.root
        assert result["count"] == (result["returned_count"] if op == "swarm_page" else 203)
        seen.extend(row[identity] for row in result[key])
        query = parse_qs(urlsplit(hub.client.get.call_args.args[0]).query)
        assert query["offset"] == [str(offset)]
        assert query["limit"] == ["100"]
        assert query["root"] == [hub.root]
        if op == "swarm_page":
            assert query["state"] == ["running"]
            assert result["desktop_swarm_state"] == "running"
        else:
            assert query["task_id"] == ["task_1"]
            assert result["desktop_task_id"] == "task_1"
        offset = result["next_offset"]
    assert seen == [f"record_{index}" for index in range(203)]
    assert offset is None
    assert result["complete"] is False, "a final page is not the whole inventory"
    assert hub.client.get.call_count == 3
    assert hub.client.close.call_count == 3
    assert all(call.kwargs["auto_start"] is False for call in hub.factory.call_args_list)
    hub.client.post.assert_not_called()


@pytest.mark.parametrize("op", ["swarm_page", "daemon_status"])
@pytest.mark.parametrize("offset", [True, -1, 100_001, "100", None, 100.0])
def test_inventory_offsets_are_bounded_typed_values_before_io(hub, op, offset):
    with pytest.raises(ValueError, match="offset"):
        dispatch(hub, op, {"root": hub.root, "task_id": "task_1", "offset": offset})
    hub.factory.assert_not_called()


@pytest.mark.parametrize("op", ["swarm_page", "daemon_status"])
@pytest.mark.parametrize("changes", [
    {"offset": 200}, {"offset": 100.0}, {"offset": True},
    {"limit": 101}, {"limit": True},
    {"total": -1}, {"total": True}, {"total": 150},
    {"returned_count": 99}, {"returned_count": 100.0},
    {"count": -1}, {"count": True},
    {"has_more": 1}, {"has_more": False},
    {"next_offset": 100}, {"next_offset": 201}, {"next_offset": None}, {"next_offset": 200.0},
    {"complete": True}, {"pagination_limited": True},
])
def test_inventory_response_cannot_change_page_identity_counts_or_continuation(hub, op, changes):
    payload = {**inventory_page(hub, op, offset=100, total=203), **changes}
    with pytest.raises(RuntimeError, match="inventory"):
        dispatch(hub, op, {"root": hub.root, "task_id": "task_1", "offset": 100}, payload)
    assert "desktop_root" not in payload
    hub.client.close.assert_called_once()


@pytest.mark.parametrize("op", ["swarm_page", "daemon_status"])
@pytest.mark.parametrize("field", ["offset", "next_offset", "returned_count", "total", "has_more"])
def test_inventory_continuation_requires_explicit_server_metadata(hub, op, field):
    payload = inventory_page(hub, op, offset=100, total=203)
    del payload[field]
    with pytest.raises(RuntimeError, match="inventory"):
        dispatch(hub, op, {"root": hub.root, "task_id": "task_1", "offset": 100}, payload)


@pytest.mark.parametrize("op", ["swarm_page", "daemon_status"])
@pytest.mark.parametrize("offset,total,complete", [(0, 0, True), (100, 3, False), (200, 203, False)])
def test_inventory_empty_and_final_pages_preserve_whole_inventory_completeness(hub, op, offset, total, complete):
    result = dispatch(hub, op, {"root": hub.root, "task_id": "task_1", "offset": offset},
                      inventory_page(hub, op, offset=offset, total=total))
    assert result["has_more"] is False
    assert result["next_offset"] is None
    assert result["complete"] is complete
    assert result["pagination_limited"] is False


@pytest.mark.parametrize("op", ["swarm_page", "daemon_status"])
def test_inventory_pagination_safety_limit_does_not_hide_remaining_records(hub, op):
    payload = inventory_page(hub, op, offset=100_000, total=100_200)
    result = dispatch(hub, op, {"root": hub.root, "task_id": "task_1", "offset": 100_000}, payload)
    assert result["has_more"] is True
    assert result["next_offset"] is None
    assert result["pagination_limited"] is True
    assert result["complete"] is False
    assert result["total"] == 100_200


@pytest.mark.parametrize("op", ["swarm_detail", "daemon_status"])
def test_record_detail_routes_do_not_acquire_inventory_paging_parameters(hub, op):
    payload = {"success": True, "root": hub.root, "task_id": "task_1",
               "daemon_id": "record_1", "swarm_id": "record_1"}
    result = dispatch(hub, op, {"root": hub.root, "task_id": "task_1", "id": "record_1",
                                "offset": True, "limit": 100_000}, payload)
    assert result is payload
    query = parse_qs(urlsplit(hub.client.get.call_args.args[0]).query)
    assert "offset" not in query and "limit" not in query


@pytest.mark.parametrize("rows", [None, {}, [None], [{"swarm_id": 42}], [{"swarm_id": "swarm_1"}] * 101])
def test_swarm_inventory_rejects_malformed_or_unbounded_rows(hub, rows):
    with pytest.raises(RuntimeError, match="Invalid swarm inventory"):
        dispatch(hub, "swarm_page", {"root": hub.root}, {"success": True, "swarms": rows})


@pytest.mark.parametrize("mutation", [
    {"default_source": "arbitrary"},
    {"sources_truncated": "false"},
    {"sources": {}},
    {"sources": [catalog()["sources"][0]] * 75},
    {"sources": [catalog()["sources"][0]] * 2},
    {"sources": [{**catalog()["sources"][0], "id": "../secret"}]},
    {"sources": [{**catalog()["sources"][0], "available": 1}]},
    {"sources": [{**catalog()["sources"][0], "family": "supervisor"}]},
    {"sources": [{**catalog()["sources"][0], "archived": True}]},
])
def test_source_catalog_preserves_fixed_and_consistent_source_identities(hub, mutation):
    with pytest.raises(RuntimeError):
        dispatch(hub, "log_sources", result={**catalog(), **deepcopy(mutation)})
    hub.client.close.assert_called_once()


def test_source_catalog_accepts_seventy_five_known_sources_including_agent_telemetry(hub):
    base = catalog()["sources"][0]
    current = [{**base, "id": family, "family": family} for family in ("hub", "hub_stderr", "supervisor", "llama_cpp")]
    archives = [{**base, "id": f"hub.{index}", "archived": True} for index in range(1, 71)]
    payload = {**catalog(), "sources": [*current, *archives, agent_source()]}
    result = dispatch(hub, "log_sources", result=payload)
    assert len(result["sources"]) == 75
    assert result["sources"][-1]["id"] == "agent_telemetry"


@pytest.mark.parametrize("op", ["log_sources", "log_tail"])
@pytest.mark.parametrize("mode,enabled", [("off", False), ("minimal", False), ("compact", True), ("full", True), ("unknown", None)])
def test_agent_source_preserves_recording_mode_and_retained_content(hub, op, mode, enabled):
    metadata = {"recording_mode": mode, "file_recording_enabled": enabled}
    if op == "log_sources":
        payload = {**catalog(), "sources": [agent_source(**metadata)]}
    else:
        payload = log_page(source="agent_telemetry", **metadata)
    result = dispatch(hub, op, {"source": "agent_telemetry", "lines": 100}, payload)
    observed = result["sources"][0] if op == "log_sources" else result
    assert observed["recording_mode"] == mode
    assert observed["file_recording_enabled"] is enabled
    assert observed["available"] is True, "retained files remain available even with recording off"
    if op == "log_tail":
        assert result["lines"] == payload["lines"]
        assert parse_qs(urlsplit(hub.client.get.call_args.args[0]).query)["source"] == ["agent_telemetry"]


@pytest.mark.parametrize("op", ["log_sources", "log_tail"])
@pytest.mark.parametrize("metadata", [
    {"recording_mode": "full", "file_recording_enabled": False},
    {"recording_mode": "minimal", "file_recording_enabled": True},
    {"recording_mode": "off", "file_recording_enabled": 0},
    {"recording_mode": "compact", "file_recording_enabled": None},
    {"recording_mode": "unknown", "file_recording_enabled": False},
    {"recording_mode": "arbitrary", "file_recording_enabled": True},
    {"recording_mode": [], "file_recording_enabled": True},
    {"recording_mode": "full"}, {"file_recording_enabled": True},
])
def test_agent_recording_metadata_cannot_claim_a_forged_or_untyped_mode(hub, op, metadata):
    payload = ({**catalog(), "sources": [agent_source(**metadata)]} if op == "log_sources"
               else log_page(source="agent_telemetry", **metadata))
    with pytest.raises(RuntimeError, match="recording metadata"):
        dispatch(hub, op, {"source": "agent_telemetry", "lines": 100}, payload)


@pytest.mark.parametrize("op", ["log_sources", "log_tail"])
def test_other_sources_cannot_be_relabelled_with_agent_recording_metadata(hub, op):
    metadata = {"recording_mode": "full", "file_recording_enabled": True}
    payload = ({**catalog(), "sources": [{**catalog()["sources"][0], **metadata}]} if op == "log_sources"
               else log_page(**metadata))
    with pytest.raises(RuntimeError, match="recording metadata"):
        dispatch(hub, op, {"source": "hub", "lines": 100}, payload)


@pytest.mark.parametrize("source", ["agent_telemetry.1", "agent_telemetry.99", "../agents.jsonl"])
def test_agent_telemetry_has_no_invented_archive_or_path_selector(hub, source):
    with pytest.raises(ValueError, match="log source"):
        dispatch(hub, "log_tail", {"source": source, "lines": 100})
    hub.factory.assert_not_called()


@pytest.mark.parametrize("field,value", [
    ("source", "../hub.log"), ("source", "/tmp/private.log"), ("source", "hub.0"),
    ("source", "hub.100"), ("source", True), ("source", "hub?lines=10000"),
    ("before", ""), ("before", "cursor&source=supervisor"), ("before", "a/b"),
    ("before", "cursor\x00"), ("before", None), ("before", "x" * 1025),
])
def test_log_source_and_cursor_input_cannot_escape_the_named_bounded_read(hub, field, value):
    with pytest.raises(ValueError):
        dispatch(hub, "log_tail", {"source": "hub", "lines": 100, field: value})
    hub.factory.assert_not_called()


@pytest.mark.parametrize("changes", [
    {"source": "supervisor"}, {"before": "another_page"}, {"available": 1},
    {"has_more": 1}, {"has_more": False, "next_cursor": "unexpected"},
    {"has_more": True, "next_cursor": None},
    {"has_more": True, "next_cursor": "a/b"},
    {"has_more": True, "next_cursor": "opaque_before"},
    {"available": False, "has_more": False, "next_cursor": None},
    {"lines": ["line"] * 101}, {"lines": [None]},
])
def test_log_pages_reject_changed_identity_or_nonprogressing_continuation(hub, changes):
    with pytest.raises(RuntimeError):
        dispatch(hub, "log_tail", {"source": "hub", "before": "opaque_before", "lines": 100},
                 log_page(**{"before": "opaque_before", **changes}))
    hub.client.close.assert_called_once()


def test_log_read_preserves_multiline_text_and_server_truncation_evidence(hub):
    payload = log_page(truncated=True, truncated_start=True, byte_limit_reached=True)
    result = dispatch(hub, "log_tail", {"source": "hub", "lines": 100}, payload)
    assert result is payload
    assert result["lines"][2] == "  raise ValueError('čtení')"
    assert result["truncated"] is True
    assert result["truncated_start"] is True
    assert result["range_start"] == 10
    assert result["next_cursor"] == "opaque_older-1"


@pytest.mark.parametrize("available,reason", [(False, "Not created"), (True, None)])
def test_missing_log_and_empty_available_log_remain_distinct(hub, available, reason):
    payload = log_page(lines=[], available=available, reason=reason, has_more=False, next_cursor=None)
    result = dispatch(hub, "log_tail", {"source": "hub", "lines": 100}, payload)
    assert result["available"] is available
    assert result["reason"] == reason
    assert result["lines"] == []


@pytest.mark.parametrize("op,args,error", [
    ("log_tail", {"source": "hub", "lines": 100},
     {"success": False, "error_code": "log_cursor_stale", "reset_required": True, "error": "File rotated"}),
    ("log_tail", {"source": "hub", "lines": 100},
     {"success": False, "error_code": "diagnostics_disabled", "error": "Detailed diagnostics disabled"}),
    ("daemon_status", {"task_id": "task_1", "id": "daemon_1"},
     {"success": False, "error": "daemon not found: daemon_1"}),
    ("task_blackboard", {"task_id": "task_1", "section": "notes"},
     {"success": False, "error": "section 'notes' not found"}),
    ("swarm_page", {}, {"success": False, "error": "agent_state is disabled"}),
])
def test_disabled_and_missing_records_remain_failures_with_their_evidence(hub, op, args, error):
    with pytest.raises(RuntimeError) as raised:
        dispatch(hub, op, {"root": hub.root, **args}, error)
    assert error["error"] in str(raised.value)
    if "error_code" in error:
        assert error["error_code"] in str(raised.value)
    hub.client.close.assert_called_once()


@pytest.mark.parametrize("offset", [True, -1, 100_001, "25", None])
def test_repair_evidence_offsets_are_bounded_integers_before_io(hub, offset):
    with pytest.raises(ValueError, match="offset"):
        dispatch(hub, "repair_priorities", {"offset": offset})
    hub.factory.assert_not_called()


@pytest.mark.parametrize("coverage", [
    {"error_offset": 24, "next_error_offset": 50},
    {"error_offset": 25.0, "next_error_offset": 50},
    {"error_offset": 25, "next_error_offset": 25},
    {"error_offset": 25, "next_error_offset": 0},
    {"error_offset": 25, "next_error_offset": True},
    {"error_offset": 25, "next_error_offset": 100_001},
])
def test_repair_evidence_continuation_matches_the_page_and_moves_forward(hub, coverage):
    with pytest.raises(RuntimeError, match="continuation"):
        dispatch(hub, "repair_priorities", {"offset": 25},
                 {"success": True, "priorities": [], "coverage": coverage})
    hub.client.close.assert_called_once()


@pytest.mark.parametrize("result", [None, [], {"priorities": []},
    {"success": True, "outcome_unknown": True, "priorities": [], "coverage": {"error_offset": 0, "next_error_offset": None}},
])
def test_unconfirmed_observability_results_are_not_empty_successes(hub, result):
    hub.client.get.return_value = result
    with pytest.raises(RuntimeError):
        dispatch(hub, "repair_priorities")
    hub.client.close.assert_called_once()


def degraded_health():
    return {"success": False, "hub_online": True, "degraded": True,
            "dependency_status": {"runtime.online": {"degraded": True, "reason": "timeout"},
                                  "telemetry": {"degraded": False}},
            "errors": [{"dependency": "runtime.online", "error": "Runtime probe timed out"}],
            "runtime_stats": {"requests": {"total": 17}}, "error": "Partial status"}


@pytest.mark.parametrize("period", ["process", "window"])
def test_overview_and_endpoint_list_use_same_repository_since_reset(hub, tmp_path, period):
    from urllib.parse import urlencode

    root = tmp_path / "Český projekt & test"
    root.mkdir()
    status = {"success": True, "loaded_model_details": []}
    stats = {"success": True, "window": "stored_since_reset", "slow_count": 2, "failing_count": 1}
    hub.client.get.side_effect = [status, stats, stats]
    summary = hub.control.read("Overview", root=str(root), period=period)
    detail = hub.control.read("Endpoint analytics", root=str(root), period=period)
    path = "/api/telemetry/endpoint-stats?" + urlencode({"root": str(root.resolve())})
    assert [entry.args[0] for entry in hub.client.get.call_args_list][-2:] == [path, path]
    for key in ("window", "slow_count", "failing_count"):
        assert summary["overview_endpoint_stats"][key] == detail[key]


@pytest.mark.parametrize(("items", "expected"), [
    ([{"unknown_calls": 3}, {"unknown_calls": 0}], 3),
    ([{"unknown_calls": 0}, {"unknown_calls": 0}], 0),
    ([{"unknown_calls": 3}], None),
    ([{"unknown_calls": 3}, {}], None),
    ([{"unknown_calls": 3}, {"unknown_calls": True}], None),
])
def test_overview_counts_only_complete_unknown_endpoint_outcomes(hub, items, expected):
    hub.client.get.side_effect = [
        {"success": True, "loaded_model_details": []},
        {"success": True, "total_items": 2, "items": items},
    ]
    snapshot = hub.control.read("Overview")
    assert snapshot["overview_endpoint_stats"].get("unknown_outcomes") == expected


def test_overview_never_falls_back_to_global_endpoint_counts_for_missing_root(hub, tmp_path):
    hub.client.get.return_value = {"success": True, "loaded_model_details": []}
    summary = hub.control.read("Overview", root=str(tmp_path / "missing"))
    assert "overview_endpoint_stats" not in summary
    assert hub.client.get.call_count == 1


def test_overview_reads_resident_model_without_replacing_light_snapshot(hub):
    status = {"success": True, "observability": {"net_cloud_token_delta_est": -12}}
    models = {"success": True, "loaded_models_available": True, "loaded_model_details": [{"name": "local:9b"}]}
    endpoints = {"window": "stored_since_reset", "total_items": 40}
    hub.client.get.side_effect = [status, models, {**endpoints, "success": True, "items": [{}]}]
    assert hub.control.read("Overview") == {
        **status, "overview_resident_models": models, "overview_endpoint_stats": endpoints,
    }


@pytest.mark.parametrize("period", ["process", "window"])
def test_models_overview_reads_partial_residency_on_first_entry_without_full_status(hub, period):
    status = {"success": True, "observability": {"active_request_count": 2}}
    resident = {"success": True, "loaded_models_available": False,
                "loaded_model_inventory_partial": True,
                "loaded_model_details": [{"name": "native:35b", "backend": "basalt-cuda",
                                          "status": "loaded", "context_length": 65536}]}
    hub.client.get.side_effect = [status, resident]
    assert hub.control.read("Models & search", period=period) == {
        **status, "overview_resident_models": resident,
    }
    assert hub.client.get.call_args_list == [
        call(f"/api/live/status?light=1&scope={period}", timeout=15.0, requires_heavy_work=False),
        call("/api/models/resident", timeout=1.5, requires_heavy_work=False),
    ]
    hub.client.post.assert_not_called()
    hub.client.close.assert_called_once()


@pytest.mark.parametrize("inventory", [
    {"loaded_model_details": []},
    {"loaded_models": ["already-reported"]},
    {"overview_resident_models": {"success": True, "loaded_model_details": []}},
])
def test_models_overview_does_not_repeat_an_already_reported_inventory(hub, inventory):
    status = {"success": True, **inventory}
    hub.client.get.return_value = status
    assert hub.control.read("Models & search") == status
    hub.client.get.assert_called_once_with("/api/live/status?light=1&scope=process",
                                           timeout=15.0, requires_heavy_work=False)
    hub.client.post.assert_not_called()


@pytest.mark.parametrize("failure", [
    TimeoutError("resident read timed out"),
    {"success": False, "loaded_model_details": []},
    {"success": True, "outcome_unknown": True, "loaded_model_details": []},
])
def test_models_overview_keeps_activity_when_residency_is_not_confirmed(hub, failure):
    status = {"success": True, "observability": {"active_request_count": 2}}
    hub.client.get.side_effect = [status, failure]
    assert hub.control.read("Models & search") == status
    assert "overview_resident_models" not in status
    assert hub.client.get.call_count == 2
    hub.client.post.assert_not_called()
    hub.client.close.assert_called_once()


@pytest.mark.parametrize("view", ["Overview", "Runtime health"])
@pytest.mark.parametrize("period", ["process", "window"])
def test_valid_degraded_health_preserves_failure_and_partial_evidence(hub, view, period):
    payload = degraded_health()
    original = deepcopy(payload)
    hub.client.get.return_value = payload
    result = hub.control.read(view, period=period)
    assert result is payload
    assert result == original
    assert result["success"] is False
    assert result["runtime_stats"]["requests"]["total"] == 17
    hub.factory.assert_called_once_with(config_path="selected-config.toml", auto_start=False)
    expected_requests = [call(f"/api/live/status?light=1&scope={period}",
                              timeout=15.0, requires_heavy_work=False)]
    if view == "Overview":
        expected_requests.append(call("/api/models/resident", timeout=1.5, requires_heavy_work=False))
        expected_requests.append(call("/api/telemetry/endpoint-stats", timeout=1.5, requires_heavy_work=False))
    assert hub.client.get.call_args_list == expected_requests
    hub.client.post.assert_not_called()
    hub.client.close.assert_called_once()


@pytest.mark.parametrize("view", ["Overview", "Runtime health"])
@pytest.mark.parametrize("changes", [
    {"hub_online": False}, {"hub_online": None}, {"degraded": False},
    {"dependency_status": []}, {"outcome_unknown": True},
])
def test_unidentified_or_outcome_unknown_health_is_not_a_valid_degraded_snapshot(hub, view, changes):
    hub.client.get.return_value = {**degraded_health(), **changes}
    with pytest.raises(RuntimeError, match="Partial status"):
        hub.control.read(view)
    hub.client.close.assert_called_once()


@pytest.mark.parametrize("view", ["Hardware", "Recent errors"])
def test_degraded_health_exception_does_not_convert_other_view_failures(hub, view):
    hub.client.get.return_value = degraded_health()
    with pytest.raises(RuntimeError, match="Partial status"):
        hub.control.read(view)
    hub.client.close.assert_called_once()


@pytest.mark.parametrize("view", ["Overview", "Runtime health"])
def test_health_transport_failure_is_not_substituted_with_an_empty_snapshot(hub, view):
    hub.client.get.side_effect = TimeoutError("Hub read timed out")
    with pytest.raises(TimeoutError, match="timed out"):
        hub.control.read(view)
    hub.client.close.assert_called_once()
    hub.client.post.assert_not_called()
