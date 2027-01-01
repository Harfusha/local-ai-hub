import threading
from unittest.mock import patch

import pytest

from local_ai_hub import nomic_candidate_execution
from tests import test_nomic_shadow_api as api


@pytest.mark.parametrize("reason", ["inventory_unknown", "registry_changed"])
def test_http_preserves_pre_dispatch_rejection(reason):
    fixture = api.ShadowServiceTests()
    rows = [{"root": "C:/project", "workspace": api.WORKSPACE, "registered_at": 123.0}]
    inventory = {"status": "unknown", "count": None, "receipts": []} if reason == "inventory_unknown" else {
        "status": "verified", "count": 0, "receipts": [],
    }
    service = fixture._service(inventory, project_rows=rows)
    if reason == "registry_changed":
        def route(owner, callback, *, wait_timeout, require_current_owner):
            changed = [{**rows[0], "registered_at": 124.0}]
            service.preprocessor._connect = lambda: fixture._Connection(changed)
            return callback(threading.Event())

        service._run_embedding_route = route

    with patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate") as run:
        result, calls = api.ShadowApiTests()._call_admin(
            api.payload(), lambda: fixture._call(service), config=service.config,
        )
    run.assert_not_called()
    assert len(calls) == 1
    assert result["error_code"] == (
        "nomic_shadow_source_inventory_unknown" if reason == "inventory_unknown"
        else "nomic_shadow_workspace_roster_changed"
    )
    assert result["operation_not_started"] is True
    assert result["request_not_sent"] is True
    assert result.get("request_dispatched") is not True
    assert result["activation_allowed"] is False


@pytest.mark.parametrize("closed", [True, False])
def test_registered_embedding_gate_refuses_before_callback(closed):
    from local_ai_hub.services import LocalAIServices

    gate = object.__new__(LocalAIServices)
    gate._embedding_route_lock = threading.Lock()
    gate.embeddings = object()
    gate._embedding_route_owner = object()
    gate._embedding_routes_closed = closed
    denial = gate._run_embedding_route(gate.embeddings, pytest.fail, require_current_owner=True)
    result, _ = api.ShadowApiTests()._call_admin(api.payload(), denial)
    assert result["error_code"] == ("embedding_routes_closed" if closed else "embedding_route_busy")
    assert result["terminal"] is closed
    assert result["retryable"] is (not closed)
    assert result["operation_not_started"] is True
    assert result["request_not_sent"] is True
    assert "request_dispatched" not in result
    assert "cleanup_unconfirmed" not in result
    assert result["activation_allowed"] is False


@pytest.mark.parametrize("cleanup", [None, True])
def test_pre_launch_candidate_rejection_stays_unsent(cleanup):
    rejection = nomic_candidate_execution._rejection("nomic_candidate_busy_or_expired")
    if cleanup is True:
        rejection["cleanup_confirmed"] = True
    result, _ = api.ShadowApiTests()._call_admin(api.payload(), rejection)
    assert result["operation_not_started"] is True
    assert result["request_not_sent"] is True
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert result["activation_allowed"] is False
    assert "request_dispatched" not in result


def test_http_preserves_dispatched_stale_artifact():
    fixture = api.ShadowServiceTests()
    rows = [{"root": "C:/project", "workspace": api.WORKSPACE, "registered_at": 123.0}]
    service = fixture._service({"status": "verified", "count": 0, "receipts": []}, project_rows=rows)
    digest = "a" * 64
    with patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", return_value={
        "success": False, "error_code": "nomic_shadow_workspace_roster_changed",
        "terminal": True, "retryable": False, "request_dispatched": True,
        "stale_candidate_retained": True, "index_path": "private/path.sqlite3",
        "artifact_binding": {"artifact_sha256": digest},
    }) as run:
        result, calls = api.ShadowApiTests()._call_admin(
            api.payload(), lambda: fixture._call(service), config=service.config,
        )
    run.assert_called_once()
    assert len(calls) == 1
    assert result["error_code"] == "nomic_shadow_workspace_roster_changed"
    assert result["request_dispatched"] is True
    assert result["stale_candidate_retained"] is True
    assert result["artifact_sha256"] == digest
    assert result.get("operation_not_started") is not True
    assert result.get("request_not_sent") is not True
    assert "index_path" not in result and "artifact_binding" not in result
