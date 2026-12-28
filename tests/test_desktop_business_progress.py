"""The desktop cached business progress read is explicit, scoped and read-only."""
import os
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from tools.desktop_dispatch import dispatch

ROOT = os.path.abspath(os.path.join(os.sep, "fixture", "project & owner"))
REQUEST = {"op": "preprocess_business_progress", "args": {"root": ROOT}}


def _bridge():
    return SimpleNamespace(explicit_root=Mock(return_value=ROOT))


def _progress():
    return {
        "scope": "selected_project_cached_card_metadata", "state": "partial",
        "source_freshness_checked": False, "card_updated_at": 123.0,
        "source_scan": {"status": "partial", "scanned_files": 0},
        "page_scan": {"status": "disabled"}, "coverage": None,
        "synthesis_pending": None,
    }


def _control(rows, **fields):
    client = Mock()
    client._online.return_value = True
    client.get.return_value = {"success": True, "projects": rows, **fields}
    control = Mock()
    control._client.return_value = client
    return control, client


def test_business_progress_uses_one_fixed_scoped_get_and_only_returns_cached_metadata():
    progress = _progress()
    bridge = _bridge()
    injected = {**progress, "raw_draft":"synthetic private draft",
        "source_scan":{**progress["source_scan"], "private_quote":"synthetic private quote"}}
    control, client = _control([{"root": ROOT, "business_logic_progress": injected,
                                  "private_project_note": "not returned"}])
    result = dispatch(bridge, control, REQUEST)
    assert result == {"success": True, "root": ROOT, "business_logic_progress": progress}
    bridge.explicit_root.assert_called_once_with(ROOT)
    control._client.assert_called_once()
    client.get.assert_called_once()
    url = urlsplit(client.get.call_args.args[0])
    assert url.path == "/api/preprocess/status" and parse_qs(url.query) == {"root": [ROOT]}
    assert client.get.call_args.kwargs == {"timeout": 15.0, "requires_heavy_work": False}
    client.post.assert_not_called()
    client.close.assert_called_once()


def test_business_progress_old_runtime_missing_is_not_empty_and_scope_is_strict():
    bridge = _bridge()
    control, client = _control([{"root": ROOT}])
    assert dispatch(bridge, control, REQUEST) == {
        "success": True, "root": ROOT, "business_logic_progress": None,
    }
    client.get.assert_called_once()
    for rows, fields in [
        ([], {}), ([{"root": "/fixture/foreign"}], {}),
        ([{"root": ROOT}, {"root": "/fixture/foreign"}], {}),
        ([{"root": ROOT}, {"root": ROOT}], {}),
        ([{"root": ROOT}], {"snapshot_stale": True}),
        ([{"root": ROOT, "business_logic_progress": []}], {}),
        ([{"root": ROOT, "business_logic_progress": {"scope": "all_projects", "source_freshness_checked": False}}], {}),
        ([{"root": ROOT, "business_logic_progress": {"scope": "selected_project_cached_card_metadata", "source_freshness_checked": True}}], {}),
        ([{"root": ROOT, "business_logic_progress": {**_progress(), "state":"invented"}}], {}),
        ([{"root": ROOT, "business_logic_progress": {**_progress(), "source_scan":{"scanned_files":True}}}], {}),
        ([{"root": ROOT, "business_logic_progress": {**_progress(), "page_scan":{"status":"future"}}}], {}),
        ([{"root": ROOT, "business_logic_progress": {**_progress(), "coverage":{"source_files":1,"files_with_current_cards":2}}}], {}),
        ([{"root": ROOT, "business_logic_progress": {**_progress(), "card_updated_at":float("inf")}}], {}),
        ([{"root": ROOT, "business_logic_progress": {**_progress(), "card_updated_at":10**500}}], {}),
        ([{"root": ROOT, "business_logic_progress": {**_progress(), "synthesis_pending":"false"}}], {}),
        ([{"root": ROOT, "business_logic_progress": {**_progress(), "state":"not_reported"}}], {}),
    ]:
        control, client = _control(rows, **fields)
        with pytest.raises(RuntimeError):
            dispatch(bridge, control, REQUEST)
        client.get.assert_called_once()
        client.post.assert_not_called()
        client.close.assert_called_once()


def test_business_progress_rejects_nonexplicit_inputs_before_transport():
    bridge = _bridge()
    control = Mock()
    for args in ({}, {"root": None}, {"root": "relative"}, {"root": ROOT, "action": "resume"},
                 {"root": ROOT, "include_vector_coverage": True}):
        with pytest.raises(ValueError):
            dispatch(bridge, control, {"op": "preprocess_business_progress", "args": args})
    control._client.assert_not_called()
    bridge.explicit_root.assert_not_called()


def test_actual_sql_card_projection_survives_bridge_without_raw_content():
    import json
    import sqlite3
    from local_ai_hub.preprocess_status import (
        _business_progress_for_project,
        fetch_derived_index_counts,
    )

    cases = [
        ({"business_logic":{"source_scan":{"status":"complete","scanned_files":0},
                            "page_scan":{"status":"complete","generated_pages":2},
                            "coverage":{"source_files":3,"files_with_current_cards":3,"complete":True},
                            "synthesis_pending":False}}, True, "recorded"),
        ({"business_logic":{"source_scan":{"status":"pending","scanned_files":0,
                            "current_file_observations_processed":16,"last_failure_code":"source_read_error"},
                            "page_scan":{"status":"partial","generated_pages":2},
                            "coverage":{"source_files":3,"files_with_current_cards":2,"complete":False},
                            "raw_statement":"synthetic private data"}}, True, "partial"),
        ({"business_logic":{"page_scan":{"status":"disabled"}}}, True, "recorded"),
        ({"other":True}, True, "not_reported"),
        ("not json", True, "invalid_card"),
        ("x" * (1_048_576 + 1), True, "card_too_large"),
        (None, True, "no_project_card"),
        (None, False, "unavailable"),
    ]
    for card, available, state in cases:
        con = sqlite3.connect(":memory:")
        try:
            con.executescript("""
                CREATE TABLE source_index(root TEXT);
                CREATE TABLE module_cards(root TEXT);
                CREATE TABLE project_cards(root TEXT PRIMARY KEY, revision_hash TEXT NOT NULL,
                                           card_json TEXT NOT NULL, updated_at REAL NOT NULL);
            """)
            if card is not None:
                raw = card if isinstance(card, str) else json.dumps(card)
                con.execute("INSERT INTO project_cards VALUES (?,?,?,?)", (ROOT, "revision", raw, 123.0))
            observations = {}
            fetch_derived_index_counts(con, [ROOT], business_card_observations=observations)
            receipt = _business_progress_for_project(ROOT, observations, root_available=available, metadata_only=False)
            assert receipt["state"] == state and receipt["source_freshness_checked"] is False
            control, client = _control([{"root": ROOT, "business_logic_progress": receipt}])
            result = dispatch(_bridge(), control, REQUEST)
            assert result["business_logic_progress"] == receipt
            assert "synthetic private data" not in repr(result)
            client.get.assert_called_once()
            client.post.assert_not_called()
        finally:
            con.close()


def test_existing_vector_measurement_remains_a_different_explicit_operation():
    bridge = _bridge()
    response = {"success":True,"projects":[{"root":ROOT}]}
    bridge.checked_post = Mock(return_value=response)
    control = Mock()
    assert dispatch(bridge, control, {"op":"preprocess_vector_coverage","args":{"root":ROOT}}) == response
    bridge.checked_post.assert_called_once_with(control, "/api/preprocess",
        {"action":"status","root":ROOT,"include_vector_coverage":True})
    control._client.assert_not_called()
